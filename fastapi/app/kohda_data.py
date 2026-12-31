# ruff: noqa
# Kohda's data access. Lets Kohda (and nobody else) read this app's database, and change rows after a workspace owner or
# admin pressed Confirm. Every request is signed by Kohda; the key below only checks signatures, so it isn't a secret.
# Keep this file as it is. To stop Kohda's access: disconnect the database in Kohda, or delete this file and its route.
# Needs the `cryptography` package.
import base64
import datetime
import json
import re
import time

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

APP = "pnl_XKRl98JIfIYuULrf"
KEY = "ino/rUkfhfsP0gE9qSkV2iGiYQVB56JEE/N3kBg8TZM="
MAX_ROWS = 200
SAMPLE = 20
MAX_COLUMNS = 8000
MAX_TEXT = 2000
WINDOW = 60  # seconds a request stays valid

SECRET = re.compile(r"passw|passwd|pwd|secret|token|api_?key|private_?key|signing_?key|encryption_?key|credential|salt|otp|(^|_)hash$|_hash|session_?id|recovery_?code|cvv|card_?number", re.I)
OUTSIDE = re.compile(r"\b(pg_read_\w+|pg_ls_\w+|pg_stat_file|pg_file_\w+|lo_import|lo_export|dblink\w*|pg_terminate_backend|pg_cancel_backend|pg_reload_conf|pg_rotate_logfile|set_config|pg_sleep\w*|load_file|outfile|dumpfile|sys_exec|sys_eval|load_extension|readfile|writefile|fts3_tokenizer|(sleep|benchmark|get_lock)\s*\()", re.I)
_seen = {}


class Refused(Exception):
    def __init__(self, status, code, message):
        super().__init__(message)
        self.status, self.code, self.message = status, code, message


def _is_secret(name):
    return bool(SECRET.search(re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", str(name))))


def _opened(body):
    def no(why):
        return Refused(401, "signature", why)

    try:
        sent = json.loads(body) if isinstance(body, (str, bytes, bytearray)) else body
        payload, signature = sent["payload"], sent["signature"]
        if len(payload) > 100000:
            raise ValueError
        Ed25519PublicKey.from_public_bytes(base64.b64decode(KEY)).verify(base64.b64decode(signature), payload.encode())
        p = json.loads(payload)
    except InvalidSignature:
        raise no("The signature is wrong.") from None
    except (KeyError, TypeError, ValueError, AttributeError):
        raise no("Not a signed request.") from None
    now = time.time()
    if p.get("app") != APP:
        raise no("Meant for another app.")
    if not isinstance(p.get("at"), (int, float)) or abs(now - p["at"]) > WINDOW:
        raise no("The request is too old.")
    for old in [k for k, until in list(_seen.items()) if until < now]:
        _seen.pop(old, None)
    if not isinstance(p.get("id"), str) or len(p["id"]) < 16 or p["id"] in _seen:
        raise no("This request was already used.")
    _seen[p["id"]] = now + 2 * WINDOW
    return p


def _plain(v, secret):
    if v is None or isinstance(v, (bool, int, float)):
        return v
    if isinstance(v, (bytes, bytearray, memoryview)):
        return "[hidden]" if secret else "(%d bytes)" % len(bytes(v))
    if isinstance(v, (datetime.datetime, datetime.date, datetime.time)):
        return v.isoformat()
    if isinstance(v, dict):
        return {str(k): _plain(x, secret or _is_secret(k)) for k, x in v.items()}
    if isinstance(v, (list, tuple, set)):
        return [_plain(x, secret) for x in list(v)[:200]]
    text = str(v)
    if secret and text:
        return "[hidden]"
    if re.match(r"\s*[\[{]", text):  # JSON that the driver gives as text: look inside it too
        try:
            return _plain(json.loads(text), False)
        except (ValueError, RecursionError):
            pass
    return text[:MAX_TEXT] + "…" if len(text) > MAX_TEXT else text


def _answered(body, engine, act):
    """Checks the request, does it, and turns whatever went wrong into an answer. act(request, note): note["at"] is how far it got."""
    note = {"at": "before"}
    try:
        return 200, {"ok": True, "engine": engine, **act(_opened(body), note)}
    except Refused as e:
        return e.status, {"ok": False, "code": e.code, "message": e.message}
    except Exception as e:
        if note["at"] == "saving":
            return 500, {"ok": False, "code": "unsure", "message": "The answer never came."}
        return 400, {"ok": False, "code": "database", "message": str(getattr(e, "orig", None) or e)[:500]}


# SQL Server needs no ; between statements, so there every word that starts another one is refused.
TSQL_OTHER = re.compile(r"\b(merge|exec|execute|drop|alter|create|truncate|grant|revoke|deny|commit|rollback|begin|save|declare|waitfor|if|while|goto|return|use|kill|dbcc|backup|restore|shutdown|reconfigure|bulk|print|raiserror|throw|output|openrowset|opendatasource|openquery|openxml|readtext|writetext|updatetext|enable|disable|send|receive|xp_\w+|sp_\w+|sql_logins|syslogins)\b", re.I)


def _tsql(sql, bad):
    bare = re.sub(r"""'(?:[^']|'')*'|\[(?:[^\]]|\]\])*\]|"(?:[^"]|"")*\"""", " x ", sql)
    if re.search(r"""--|/\*|['"\[]""", bare):
        raise bad("No comments, and every quote and bracket closed, please.")
    other = TSQL_OTHER.search(bare)
    if other:
        raise bad(other[0] + " can't be used here (a column with that name goes in [brackets]).")

    def count(words):
        return len(re.findall(r"\b(?:%s)\b" % words, bare, re.I))

    def starts(words):
        return bool(re.match(r"\s*(?:%s)\b" % words, bare, re.I))

    if count("insert|update|delete") > (1 if starts("insert|update|delete") else 0) or count("set") > (1 if starts("update") else 0):
        raise bad("Send one statement.")
    if count("into") > (1 if starts("insert") else 0):
        raise bad("INTO can't be used here.")


def _checked(sql, words, engine):
    mysql = engine == "mysql"

    def bad(why):
        return Refused(400, "refused", why)

    if not isinstance(sql, str) or not sql.strip():
        raise bad("The SQL is empty.")
    if ";" in sql:
        raise bad("Send one statement, with no ; anywhere in it.")
    word = re.match(r"\s*([A-Za-z]+)", sql)
    if not word or word[1].lower() not in words:
        raise bad("Start with " + ", ".join(words).upper() + ".")
    bare = re.sub(r"[\"`]", "", sql)
    outside = OUTSIDE.search(bare)
    if outside:
        raise bad(outside[0] + " can't be used here.")
    if mysql and re.search(r"\bmysql\s*\.", bare, re.I):
        raise bad("The server's own tables can't be used here.")
    if mysql and re.match(r"\s*show\b", sql, re.I) and not re.match(r"\s*show\s+(full\s+)?(create\s+table|tables|columns|index|table\s+status)\b", sql, re.I):
        raise bad("Only SHOW TABLES, COLUMNS, INDEX and CREATE TABLE work here.")
    if engine == "mssql":
        _tsql(sql, bad)
    return sql.strip()


def _table(columns, rows, most, sql):
    # a statement that names a secret column could show it under another name: then no text is shown
    named = any(_is_secret(w) for w in re.findall(r"\w+", re.sub(r"'[^']*'", "", sql)))
    return {"columns": list(columns), "hidden": named,
            "rows": [[_plain(v, named or _is_secret(columns[i])) for i, v in enumerate(r)] for r in rows[:most]]}


TABLES = {
    "postgresql": """select n.nspname::text as s, c.relname::text as t, c.reltuples::float8 as n, a.attname::text as c,
  format_type(a.atttypid, a.atttypmod) as k, not a.attnotnull as nullable, pg_get_expr(d.adbin, d.adrelid) as def,
  exists (select 1 from pg_constraint p where p.conrelid = c.oid and p.contype = 'p' and a.attnum = any(p.conkey)) as pk,
  (select f.confrelid::regclass::text || '.' || fa.attname::text from pg_constraint f join pg_attribute fa on fa.attrelid = f.confrelid
    and fa.attnum = f.confkey[1] where f.conrelid = c.oid and f.contype = 'f' and f.conkey[1] = a.attnum and cardinality(f.conkey) = 1 limit 1) as ref,
  (select json_agg(e.enumlabel order by e.enumsortorder)::text from pg_enum e where e.enumtypid = a.atttypid) as vals
from pg_class c join pg_namespace n on n.oid = c.relnamespace join pg_attribute a on a.attrelid = c.oid and a.attnum > 0 and not a.attisdropped
left join pg_attrdef d on d.adrelid = c.oid and d.adnum = a.attnum
where c.relkind in ('r', 'p', 'v', 'm', 'f') and not c.relispartition and n.nspname <> 'information_schema' and left(n.nspname, 3) <> 'pg_'
  and has_schema_privilege(n.oid, 'usage') and has_table_privilege(c.oid, 'select')
order by (n.nspname <> 'public'), n.nspname, c.relname, a.attnum limit 8000""",
    "mysql": """select '' as s, c.table_name as t, coalesce(b.table_rows, -1) as n, c.column_name as c, c.column_type as k,
  c.is_nullable = 'YES' as nullable, c.column_default as def, c.column_key = 'PRI' as pk,
  (select concat(u.referenced_table_name, '.', u.referenced_column_name) from information_schema.key_column_usage u
    where u.table_schema = c.table_schema and u.table_name = c.table_name and u.column_name = c.column_name
    and u.referenced_table_name is not null limit 1) as ref, null as vals
from information_schema.columns c join information_schema.tables b on b.table_schema = c.table_schema and b.table_name = c.table_name
where c.table_schema = database() order by c.table_name, c.ordinal_position limit 8000""",
    "sqlite": """select '' as s, m.name as t, -1 as n, p.name as c, p.type as k, p."notnull" = 0 as nullable, p.dflt_value as def, p.pk > 0 as pk,
  (select f."table" || '.' || coalesce(f."to", 'id') from pragma_foreign_key_list(m.name) f where f."from" = p.name limit 1) as ref, null as vals
from sqlite_master m join pragma_table_info(m.name) p
where m.type in ('table', 'view') and m.name not like 'sqlite_%' order by m.name, p.cid limit 8000""",
    "mssql": """select top (8000) case when s.name = 'dbo' then '' else s.name end as s, o.name as t,
  coalesce((select sum(p.rows) from sys.partitions p where p.object_id = o.object_id and p.index_id in (0, 1)), -1) as n, c.name as c,
  y.name as k, c.is_nullable as nullable, object_definition(c.default_object_id) as def,
  case when exists (select 1 from sys.index_columns ic join sys.indexes i on i.object_id = ic.object_id and i.index_id = ic.index_id
    where i.is_primary_key = 1 and ic.object_id = c.object_id and ic.column_id = c.column_id) then 1 else 0 end as pk,
  (select top (1) object_name(f.referenced_object_id) + '.' + col_name(f.referenced_object_id, f.referenced_column_id)
    from sys.foreign_key_columns f where f.parent_object_id = c.object_id and f.parent_column_id = c.column_id) as ref, null as vals
from sys.objects o join sys.schemas s on s.schema_id = o.schema_id join sys.columns c on c.object_id = o.object_id
join sys.types y on y.user_type_id = c.user_type_id where o.type in ('U', 'V') and o.is_ms_shipped = 0
order by s.name, o.name, c.column_id""",
}
NAME = {"postgresql": "select current_database()::text as name", "mysql": "select database() as name",
        "sqlite": "select 'SQLite' as name", "mssql": "select db_name() as name"}


class _Undo(Exception):
    pass


def _one_transaction(run, engine):
    """Fails unless everything here really shares one transaction, so nothing Kohda only tries can stay."""
    no = Refused(500, "no_transaction", "The route doesn't run in one transaction.")
    if engine == "mssql":
        if not run("select @@trancount as n", "rows")[1][0][0] > 0:
            raise no
    elif engine == "sqlite":
        try:
            run("begin", "count")
        except Exception as e:
            if "within a transaction" in str(e).lower():
                return  # already in one
            raise no from None
        run("rollback", "count")
        raise no
    else:
        try:
            run("savepoint kohda_check", "count")
            run("release savepoint kohda_check", "count")
        except Exception as e:
            if "prepared statement protocol" not in str(e).lower():
                raise no from None


def _batch(limits, sql):
    # SQL Server: its own batch, so the limits end with it and never reach the app's other queries
    return "exec sp_executesql N'%s'" % ("set nocount on; %s set lock_timeout 5000; %s" % (limits, sql)).replace("'", "''")


def _work(run, p, engine):
    op, pg = p.get("op"), engine == "postgresql"
    if pg:
        if op in ("tables", "query"):
            run("set transaction read only", "count")
        run("set local statement_timeout = '15s'", "count")
        run("set local lock_timeout = '5s'", "count")
    _one_transaction(run, engine)
    if op == "tables":
        name = run(NAME[engine], "rows")[1][0][0]
        return {"database": _plain(name, False), "columns": [[_plain(v, False) for v in r] for r in run(TABLES[engine], "rows")[1]]}
    if op == "query":
        words = {"postgresql": ["select", "with", "table", "values", "explain", "show"], "mysql": ["select", "with", "show", "explain"],
                 "sqlite": ["select", "with", "values", "explain"], "mssql": ["select", "with"]}[engine]
        sql = _checked(p.get("sql"), words, engine)
        if engine == "mssql":
            whole = _batch("set rowcount %d;" % (MAX_ROWS + 1), sql)
        elif re.match(r"\s*(show|explain)\b", sql, re.I):
            whole = sql
        else:
            hint = "/*+ MAX_EXECUTION_TIME(15000) */ " if engine == "mysql" else ""
            whole = "select %s* from (\n%s\n) as kohda_q limit %d" % (hint, sql, MAX_ROWS + 1)
        columns, rows, _ = run(whole, "rows")
        shown = _table(columns, rows, MAX_ROWS, sql)
        return {**shown, "count": len(shown["rows"]), "more": len(rows) > MAX_ROWS}
    if op not in ("preview", "change"):
        raise Refused(400, "refused", "Unknown request.")
    sql = _checked(p.get("sql"), ["insert", "update", "delete"], engine)
    if op == "change" and not (type(p.get("rows")) is int and p["rows"] > 0):
        raise Refused(400, "refused", "No row count.")
    if engine == "mysql":
        names = run("select table_name as t from information_schema.tables where table_schema = database()"
                    " and table_type = 'BASE TABLE' and engine not in ('InnoDB', 'ndbcluster')", "rows")[1]
        for (name,) in names:
            if str(name).lower() in sql.lower():
                raise Refused(400, "refused", "%s can't undo changes (its engine has no transactions), so Kohda doesn't change it." % name)
    returning = engine in ("postgresql", "sqlite") and bool(re.search(r"\breturning\b", sql, re.I))
    columns, rows = [], []
    if engine == "mssql":
        count = run(_batch("", sql + "; select @@rowcount as n"), "rows")[1][0][0]
    else:
        columns, rows, count = run(sql, "rows" if returning else "count")
        if pg:
            run("set constraints all immediate", "count")
        if engine == "sqlite":
            count = run("select changes() as n", "rows")[1][0][0]
    if count is None or count < 0:
        if not returning:
            raise Refused(500, "no_count", "The database didn't say how many rows it touched.")
        count = len(rows)
    if op == "change":
        return {"count": count, "changed": count == p["rows"]}
    return {**(_table(columns, rows, SAMPLE, sql) if returning else {"columns": [], "rows": []}), "count": count}


def kohda_data(body, *, engine, transaction):
    """body: the request's body (bytes, text or parsed JSON). engine: "postgresql", "mysql" (MariaDB too), "sqlite" or "mssql".
    transaction(work): opens one transaction with the app's own database connection and calls work(run) inside it. It must
    commit when work returns and roll back when work raises. run(sql, want) sends the text as it is, with no parameters
    (a % in it stays a %), and returns (column names, rows as lists, number of rows touched).
    Returns (status, answer): send answer as JSON with that status."""
    def act(p, note):
        if engine not in TABLES:
            raise Refused(500, "engine", "The route names a database Kohda doesn't know.")
        state = {"answer": None, "undoing": False}

        def work(run):
            state["answer"] = _work(run, p, engine)
            if p.get("op") == "change" and state["answer"]["changed"]:
                note["at"] = "saving"
                return
            state["undoing"] = True
            raise _Undo("kohda: undo")

        try:
            transaction(work)
        except Exception:
            if not state["undoing"]:
                raise
            return state["answer"]
        if state["undoing"]:
            raise Refused(500, "not_undone", "The route didn't roll its transaction back.")
        return state["answer"]

    return _answered(body, engine, act)
