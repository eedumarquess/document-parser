// Runs once, when the database is empty. The application only reaches its own database.
db.getSiblingDB("document-parser").createUser({
  user: "document-parser",
  pwd: process.env.MONGO_APP_PASSWORD,
  roles: [{ role: "readWrite", db: "document-parser" }],
});
