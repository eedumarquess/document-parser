"""MongoDB connection, transactions and the small collection helper used by every repository."""

from collections.abc import Awaitable, Callable, Mapping, Sequence
from contextvars import ContextVar
from typing import Any

from pymongo import AsyncMongoClient, IndexModel
from pymongo.asynchronous.client_session import AsyncClientSession
from pymongo.asynchronous.collection import AsyncCollection
from pymongo.asynchronous.database import AsyncDatabase

type Document = dict[str, Any]
type Sort = Sequence[tuple[str, int]]

_current_session: ContextVar[AsyncClientSession | None] = ContextVar("mongo_session", default=None)


class MongoProvider:
    """Connects on first use, so building the application does not need a running database."""

    def __init__(self, uri: str) -> None:
        self._uri = uri
        self._client: AsyncMongoClient[Document] | None = None

    @property
    def client(self) -> AsyncMongoClient[Document]:
        if self._client is None:
            self._client = AsyncMongoClient(self._uri, tz_aware=True)
        return self._client

    @property
    def database(self) -> AsyncDatabase[Document]:
        return self.client.get_default_database("test")

    async def close(self) -> None:
        if self._client is not None:
            await self._client.close()
            self._client = None


class MongoUnitOfWork:
    """Runs the work in a transaction; repositories join it through the current session."""

    def __init__(self, provider: MongoProvider) -> None:
        self._provider = provider

    async def run_in_transaction[T](self, work: Callable[[], Awaitable[T]]) -> T:
        async def in_session(session: AsyncClientSession) -> T:
            token = _current_session.set(session)
            try:
                return await work()
            finally:
                _current_session.reset(token)

        async with self._provider.client.start_session() as session:
            return await session.with_transaction(in_session)


class MongoCollection:
    """One collection: creates its indexes once and always uses the current transaction."""

    def __init__(self, provider: MongoProvider, name: str, indexes: Sequence[IndexModel]) -> None:
        self._provider = provider
        self._name = name
        self._indexes = indexes
        self._indexes_ready = False

    async def raw(self) -> AsyncCollection[Document]:
        collection = self._provider.database[self._name]
        if not self._indexes_ready:
            await collection.create_indexes(list(self._indexes))
            self._indexes_ready = True
        return collection

    @property
    def session(self) -> AsyncClientSession | None:
        return _current_session.get()

    async def find_one(self, query: Mapping[str, Any], sort: Sort | None = None) -> Document | None:
        return await (await self.raw()).find_one(query, sort=sort, session=self.session)

    async def find(self, query: Mapping[str, Any], sort: Sort, limit: int = 0) -> list[Document]:
        """A limit of 0 brings everything."""
        cursor = (await self.raw()).find(query, session=self.session).sort(sort).limit(limit)
        return await cursor.to_list()

    async def upsert(self, key: Mapping[str, Any], document: Document) -> None:
        await (await self.raw()).replace_one(key, document, upsert=True, session=self.session)

    async def replace_existing(self, query: Mapping[str, Any], document: Document) -> bool:
        result = await (await self.raw()).replace_one(query, document, session=self.session)
        return result.matched_count == 1
