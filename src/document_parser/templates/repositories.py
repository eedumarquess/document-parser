"""Template repositories. Records are immutable, so the in-memory one can hand them out directly."""

from pymongo import IndexModel
from pymongo.errors import DuplicateKeyError

from ..infrastructure.mongo import Document, MongoCollection, MongoProvider
from ..kernel.errors import ConflictError
from .template import TemplateRecord, TemplateStatus
from .text_folding import fold_for_matching


def _duplicate_name(template: TemplateRecord) -> ConflictError:
    return ConflictError("A template with this name already exists", {"name": template.name})


def _concurrent_change(template: TemplateRecord) -> ConflictError:
    return ConflictError(
        "Template was modified concurrently; reload and retry", {"templateId": template.template_id}
    )


class InMemoryTemplateRepository:
    def __init__(self) -> None:
        self._items: dict[str, TemplateRecord] = {}

    async def find_by_id(self, template_id: str) -> TemplateRecord | None:
        return self._items.get(template_id)

    async def list_published(self) -> list[TemplateRecord]:
        return [template for template in self._sorted() if template.published is not None]

    async def insert(self, template: TemplateRecord) -> TemplateRecord:
        name_key = fold_for_matching(template.name)
        if template.template_id in self._items or any(
            fold_for_matching(item.name) == name_key for item in self._items.values()
        ):
            raise _duplicate_name(template)
        return self._store(template.evolve(revision=1))

    async def update(self, template: TemplateRecord) -> TemplateRecord:
        current = self._items.get(template.template_id)
        if current is None or current.revision != template.revision:
            raise _concurrent_change(template)
        return self._store(template.evolve(revision=template.revision + 1))

    async def list_by_status(self, status: TemplateStatus | None = None) -> list[TemplateRecord]:
        return [template for template in self._sorted() if status is None or template.status == status]

    def _store(self, template: TemplateRecord) -> TemplateRecord:
        self._items[template.template_id] = template
        return template

    def _sorted(self) -> list[TemplateRecord]:
        return sorted(self._items.values(), key=lambda item: (fold_for_matching(item.name), item.name))


class MongoTemplateRepository:
    def __init__(self, provider: MongoProvider) -> None:
        self._collection = MongoCollection(
            provider,
            "templates",
            [
                IndexModel([("templateId", 1)], unique=True),
                IndexModel([("nameKey", 1)], unique=True),
                IndexModel([("status", 1), ("versions.status", 1)]),
            ],
        )

    async def find_by_id(self, template_id: str) -> TemplateRecord | None:
        stored = await self._collection.find_one({"templateId": template_id})
        return None if stored is None else TemplateRecord.model_validate(stored)

    async def list_published(self) -> list[TemplateRecord]:
        return await self._find({"status": "ACTIVE", "versions.status": "PUBLISHED"})

    async def insert(self, template: TemplateRecord) -> TemplateRecord:
        stored = template.evolve(revision=1)
        collection = await self._collection.raw()
        try:
            await collection.insert_one(self._to_document(stored))
        except DuplicateKeyError as error:
            raise _duplicate_name(template) from error
        return stored

    async def update(self, template: TemplateRecord) -> TemplateRecord:
        stored = template.evolve(revision=template.revision + 1)
        replaced = await self._collection.replace_existing(
            {"templateId": template.template_id, "revision": template.revision}, self._to_document(stored)
        )
        if not replaced:
            raise _concurrent_change(template)
        return stored

    async def list_by_status(self, status: TemplateStatus | None = None) -> list[TemplateRecord]:
        return await self._find({} if status is None else {"status": status})

    async def _find(self, query: Document) -> list[TemplateRecord]:
        stored = await self._collection.find(query, [("name", 1)])
        return [TemplateRecord.model_validate(item) for item in stored]

    @staticmethod
    def _to_document(template: TemplateRecord) -> Document:
        """nameKey makes the unique index ignore case and accents."""
        return {**template.to_document(), "nameKey": fold_for_matching(template.name)}
