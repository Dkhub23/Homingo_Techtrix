"""Local authentication and business membership registry."""

import os
import re
import sqlite3
from contextlib import contextmanager
from werkzeug.security import check_password_hash, generate_password_hash


ROLES = ("Admin", "Editor", "Viewer")


@contextmanager
def _connect(path):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    connection = sqlite3.connect(path, timeout=10)
    connection.row_factory = sqlite3.Row
    connection.execute("pragma foreign_keys=on")
    try:
        with connection:
            yield connection
    finally:
        connection.close()


def initialize(path):
    with _connect(path) as connection:
        connection.executescript("""
            create table if not exists businesses (
                id integer primary key,
                name text not null collate nocase unique,
                db_path text not null unique,
                upload_path text not null,
                report_path text not null,
                created_at text not null
            );
            create table if not exists users (
                id integer primary key,
                username text not null collate nocase unique,
                password_hash text not null,
                created_at text not null
            );
            create table if not exists memberships (
                user_id integer not null references users(id) on delete cascade,
                business_id integer not null references businesses(id) on delete cascade,
                role text not null check(role in ('Admin','Editor','Viewer')),
                primary key(user_id,business_id)
            );
        """)


def _valid_username(username):
    normalized = (username or "").strip().lower()
    if not re.fullmatch(r"[a-z0-9][a-z0-9_.-]{2,31}", normalized):
        raise ValueError("Username must be 3-32 characters using letters, numbers, dots, underscores or hyphens.")
    return normalized


def _valid_password(password):
    if len(password or "") < 12:
        raise ValueError("Password must be at least 12 characters.")


def owner_exists(path):
    with _connect(path) as connection:
        return connection.execute(
            "select 1 from memberships where role='Admin' limit 1"
        ).fetchone() is not None


def has_users(path):
    with _connect(path) as connection:
        return connection.execute("select 1 from users limit 1").fetchone() is not None


def create_initial_owner(path, username, password, business_name, db_path, upload_path, report_path, created_at):
    normalized = _valid_username(username)
    _valid_password(password)
    name = (business_name or "").strip()
    if not name or len(name) > 100:
        raise ValueError("Business name is required and must be 100 characters or fewer.")
    password_hash = generate_password_hash(password)
    with _connect(path) as connection:
        connection.execute("begin immediate")
        if connection.execute("select 1 from users limit 1").fetchone():
            raise ValueError("Initial setup has already been completed. Please sign in.")
        business_id = connection.execute(
            "insert into businesses(name,db_path,upload_path,report_path,created_at) values(?,?,?,?,?)",
            (name, db_path, upload_path, report_path, created_at),
        ).lastrowid
        user_id = connection.execute(
            "insert into users(username,password_hash,created_at) values(?,?,?)",
            (normalized, password_hash, created_at),
        ).lastrowid
        connection.execute(
            "insert into memberships(user_id,business_id,role) values(?,?,'Admin')",
            (user_id, business_id),
        )
        return user_id, business_id


def authenticate(path, username, password):
    normalized = (username or "").strip().lower()
    with _connect(path) as connection:
        user = connection.execute(
            "select * from users where username=?", (normalized,)
        ).fetchone()
        if not user or not check_password_hash(user["password_hash"], password or ""):
            return None
        return dict(user)


def user_by_id(path, user_id):
    with _connect(path) as connection:
        row = connection.execute(
            "select id,username,created_at from users where id=?", (user_id,)
        ).fetchone()
        return dict(row) if row else None


def memberships_for_user(path, user_id):
    with _connect(path) as connection:
        rows = connection.execute("""
            select b.id,b.name,b.db_path,b.upload_path,b.report_path,m.role
            from memberships m join businesses b on b.id=m.business_id
            where m.user_id=? order by b.name collate nocase
        """, (user_id,)).fetchall()
        return [dict(row) for row in rows]


def business_by_id(path, business_id):
    with _connect(path) as connection:
        row = connection.execute(
            "select * from businesses where id=?", (business_id,)
        ).fetchone()
        return dict(row) if row else None


def rename_business(path, business_id, name):
    name = (name or "").strip()
    if not name or len(name) > 100:
        raise ValueError("Business name is required and must be 100 characters or fewer.")
    try:
        with _connect(path) as connection:
            cursor = connection.execute(
                "update businesses set name=? where id=?", (name, business_id)
            )
            if not cursor.rowcount:
                raise ValueError("Business workspace was not found.")
    except sqlite3.IntegrityError as error:
        raise ValueError("A business with that name already exists.") from error


def create_business(path, name, db_path, upload_path, report_path, user_id, created_at):
    name = (name or "").strip()
    if not name or len(name) > 100:
        raise ValueError("Business name is required and must be 100 characters or fewer.")
    try:
        with _connect(path) as connection:
            connection.execute("begin immediate")
            business_id = connection.execute(
                "insert into businesses(name,db_path,upload_path,report_path,created_at) values(?,?,?,?,?)",
                (name, db_path, upload_path, report_path, created_at),
            ).lastrowid
            connection.execute(
                "insert into memberships(user_id,business_id,role) values(?,?,'Admin')",
                (user_id, business_id),
            )
            return business_id
    except sqlite3.IntegrityError as error:
        raise ValueError("A business with that name already exists.") from error


def list_members(path, business_id):
    with _connect(path) as connection:
        rows = connection.execute("""
            select u.id,u.username,m.role
            from memberships m join users u on u.id=m.user_id
            where m.business_id=? order by u.username collate nocase
        """, (business_id,)).fetchall()
        return [dict(row) for row in rows]


def add_member(path, business_id, username, password, role, created_at):
    normalized = _valid_username(username)
    if role not in ROLES:
        raise ValueError("Choose a valid team role.")
    with _connect(path) as connection:
        connection.execute("begin immediate")
        user = connection.execute("select id from users where username=?", (normalized,)).fetchone()
        if user:
            user_id = user["id"]
            if connection.execute(
                "select 1 from memberships where user_id=? and business_id=?",
                (user_id, business_id),
            ).fetchone():
                raise ValueError("That user is already assigned to this business.")
        else:
            _valid_password(password)
            user_id = connection.execute(
                "insert into users(username,password_hash,created_at) values(?,?,?)",
                (normalized, generate_password_hash(password), created_at),
            ).lastrowid
        connection.execute(
            "insert into memberships(user_id,business_id,role) values(?,?,?)",
            (user_id, business_id, role),
        )


def update_member_role(path, business_id, user_id, role):
    if role not in ROLES:
        raise ValueError("Choose a valid team role.")
    with _connect(path) as connection:
        connection.execute("begin immediate")
        current = connection.execute(
            "select role from memberships where user_id=? and business_id=?",
            (user_id, business_id),
        ).fetchone()
        if not current:
            raise ValueError("Team member was not found.")
        if current["role"] == "Admin" and role != "Admin":
            admins = connection.execute(
                "select count(*) from memberships where business_id=? and role='Admin'",
                (business_id,),
            ).fetchone()[0]
            if admins <= 1:
                raise ValueError("A business must keep at least one Admin.")
        connection.execute(
            "update memberships set role=? where user_id=? and business_id=?",
            (role, user_id, business_id),
        )


def remove_member(path, business_id, user_id):
    with _connect(path) as connection:
        connection.execute("begin immediate")
        current = connection.execute(
            "select role from memberships where user_id=? and business_id=?",
            (user_id, business_id),
        ).fetchone()
        if not current:
            raise ValueError("Team member was not found.")
        if current["role"] == "Admin":
            admins = connection.execute(
                "select count(*) from memberships where business_id=? and role='Admin'",
                (business_id,),
            ).fetchone()[0]
            if admins <= 1:
                raise ValueError("A business must keep at least one Admin.")
        connection.execute(
            "delete from memberships where user_id=? and business_id=?",
            (user_id, business_id),
        )
