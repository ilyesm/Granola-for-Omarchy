#!/usr/bin/env python3
"""Re-apply Granola's native patches to upstream better-sqlite3-multiple-ciphers.

Newer Granola builds (v13 of the module, N-API) no longer ship the C++ source
inside app.asar.unpacked, only a macOS binary. Granola's JS still calls
db.updateHook((op, dbName, table, rowid) => ...) and its binding.js notes the
fork also compiles with SQLITE_ENABLE_BYTECODE_VTAB. Both are small, so patch
them into the matching upstream npm release instead.

Usage: patch_bs3.py <unpacked npm package dir>
"""
import sys
from pathlib import Path

root = Path(sys.argv[1])


def patch(rel: str, anchor: str, insert: str, *, before: bool = False) -> None:
    path = root / rel
    text = path.read_text()
    if insert.strip() in text:
        return  # already patched
    if text.count(anchor) != 1:
        sys.exit(f"patch_bs3: anchor not found exactly once in {rel}: {anchor!r}")
    new = insert + anchor if before else anchor + insert
    path.write_text(text.replace(anchor, new, 1))


patch(
    "src/objects/database.hpp",
    "\tstatic NODE_METHOD(JS_unsafeMode);\n",
    "\tstatic NODE_METHOD(JS_updateHook);\n"
    "\tstatic void UpdateHook(void* self, int op, const char* db_name, const char* table, sqlite3_int64 rowid);\n",
)
patch(
    "src/objects/database.hpp",
    "\tstd::set<Backup*, CompareBackup> backups;\n",
    "\tNapi::Reference<Napi::Value> update_hook;\n"
    "\tnapi_env update_hook_env = nullptr;\n",
)
patch(
    "src/objects/database.cpp",
    '\t\tPrototypeMethod<Database, &Database::JS_unsafeMode>("unsafeMode", addon),\n',
    '\t\tPrototypeMethod<Database, &Database::JS_updateHook>("updateHook", addon),\n',
)
patch(
    "src/objects/database.cpp",
    "NODE_GETTER(Database::JS_open) {",
    r"""NODE_METHOD(Database::JS_updateHook) {
	UNWRAP_OR_RETURN(Database, db, info.This());
	REQUIRE_DATABASE_OPEN(db);
	Napi::Env env = info.Env();
	if (info.Length() == 0 || info[0].IsNull() || info[0].IsUndefined()) {
		sqlite3_update_hook(db->db_handle, NULL, NULL);
		db->update_hook.Reset();
		db->update_hook_env = nullptr;
		return env.Undefined();
	}
	REQUIRE_ARGUMENT_FUNCTION(first, Napi::Function fn);
	db->update_hook.Reset(fn, 1);
	db->update_hook_env = env;
	sqlite3_update_hook(db->db_handle, Database::UpdateHook, db);
	return env.Undefined();
}

// Runs synchronously inside sqlite3_step(), i.e. on the JS thread while a
// statement is executing, so calling back into JS here is safe.
void Database::UpdateHook(void* self, int op, const char* db_name, const char* table, sqlite3_int64 rowid) {
	Database* db = static_cast<Database*>(self);
	if (db->update_hook.IsEmpty() || db->update_hook_env == nullptr) return;
	Napi::Env env(db->update_hook_env);
	if (env.IsExceptionPending()) return;
	Napi::HandleScope scope(env);
	const char* op_name = op == SQLITE_INSERT ? "INSERT"
		: op == SQLITE_UPDATE ? "UPDATE"
		: op == SQLITE_DELETE ? "DELETE" : "UNKNOWN";
	napi_value args[4] = {
		StringFromUtf8(env, op_name, -1),
		StringFromUtf8(env, db_name ? db_name : "", -1),
		StringFromUtf8(env, table ? table : "", -1),
		Napi::Number::New(env, static_cast<double>(rowid)),
	};
	SafeCall(env, db->update_hook.Value().As<Napi::Function>(), env.Undefined(), 4, args);
	// A throwing listener must not abort the write that triggered it.
	if (env.IsExceptionPending()) {
		napi_value ignored;
		napi_get_and_clear_last_exception(env, &ignored);
	}
}

""",
    before=True,
)
patch(
    "deps/defines.gypi",
    "    'SQLITE_ENABLE_COLUMN_METADATA',\n",
    "    'SQLITE_ENABLE_BYTECODE_VTAB',\n",
)
print("    patched upstream source: updateHook(), SQLITE_ENABLE_BYTECODE_VTAB")
