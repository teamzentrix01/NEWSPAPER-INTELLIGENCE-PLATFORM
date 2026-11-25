"""Interactive first-organization provisioning."""

import argparse
from getpass import getpass
from .db import add, engine, members, one, org, users
from .security import password_hash


def create(name, email, password):
    if len(password) < 12:
        raise ValueError("Use at least 12 characters")
    with engine.begin() as c:
        if one(c, users, users.c.email == email.casefold().strip()):
            raise ValueError("Email already exists")
        oid = add(c, org, name=name)
        uid = add(c, users, email=email.casefold().strip(), password_hash=password_hash(password))
        add(c, members, org_id=oid, user_id=uid, role="admin")
        return oid


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("organization")
    p.add_argument("email")
    a = p.parse_args()
    print("Organization ID:", create(a.organization, a.email, getpass("Admin password: ")))
