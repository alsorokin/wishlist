from collections import defaultdict

from fastapi import HTTPException
from sqlalchemy import delete, select, text, update

from .models import LibraryClaim, LibraryMatch, LibraryRecord, WishlistEntry, WishlistListing
from .stores import normalized_title


def direct_links(db, profile_id):
    links = defaultdict(set)
    for record_id, entry_id in db.execute(
        select(LibraryClaim.record_id, WishlistListing.entry_id)
        .join(WishlistListing, (WishlistListing.profile_id == LibraryClaim.profile_id)
              & (WishlistListing.store == LibraryClaim.store)
              & (WishlistListing.product_id == LibraryClaim.product_id))
        .where(LibraryClaim.profile_id == profile_id)
    ):
        links[record_id].add(entry_id)
    return links


def owned_stores(db, profile_id):
    links = direct_links(db, profile_id)
    for record_id, entry_id in db.execute(select(LibraryMatch.record_id, LibraryMatch.entry_id)
                                         .filter_by(profile_id=profile_id, status="confirmed")):
        links.setdefault(record_id, {entry_id})
    result = defaultdict(set)
    for record_id, store in db.execute(select(LibraryClaim.record_id, LibraryClaim.store)
                                       .filter_by(profile_id=profile_id)):
        # A merged game can acquire conflicting listings later. Never guess between them.
        targets = links.get(record_id)
        if targets and len(targets) == 1:
            result[next(iter(targets))].add(store)
    return {entry_id: sorted(stores) for entry_id, stores in result.items()}


def snapshot(db, profile_id):
    entries = dict(db.execute(select(WishlistEntry.id, WishlistEntry.title)
                              .filter_by(profile_id=profile_id)).all())
    by_title = defaultdict(list)
    for entry_id, title in entries.items():
        by_title[normalized_title(title)].append(entry_id)

    decisions = defaultdict(dict)
    for item in db.scalars(select(LibraryMatch).filter_by(profile_id=profile_id)):
        decisions[item.record_id][item.entry_id] = item.status
    links = direct_links(db, profile_id)
    claims = defaultdict(list)
    for claim in db.scalars(select(LibraryClaim).filter_by(profile_id=profile_id).order_by(LibraryClaim.id)):
        claims[claim.record_id].append(claim)

    games, matches = [], []
    for record in db.scalars(select(LibraryRecord).filter_by(profile_id=profile_id)
                             .order_by(LibraryRecord.id.desc())):
        evidence = claims[record.id]
        games.append({
            "id": record.id, "title": record.title, "created_at": record.created_at.isoformat(" "),
            "claims": [{"id": c.id, "store": c.store, "source": c.source,
                        "title": c.title, "product_id": c.product_id} for c in evidence],
        })
        statuses = decisions[record.id]
        direct = links.get(record.id)
        if direct:
            for entry_id, status in statuses.items():
                if status == "confirmed":
                    statuses[entry_id] = "overridden"
            for entry_id in direct:
                if len(direct) > 1:
                    statuses[entry_id] = "conflict"
                elif statuses.get(entry_id) == "overridden":
                    statuses[entry_id] = "confirmed_direct"
                else:
                    statuses[entry_id] = "direct"
        elif "confirmed" not in statuses.values():
            for claim in evidence:
                for entry_id in by_title[claim.normalized_title]:
                    statuses.setdefault(entry_id, "pending")
        for entry_id, status in statuses.items():
            matches.append({"record_id": record.id, "entry_id": entry_id,
                            "title": entries[entry_id], "status": status})
    return {"games": games, "matches": matches}


def get_record(db, profile_id, record_id):
    record = db.scalar(select(LibraryRecord).filter_by(profile_id=profile_id, id=record_id))
    if not record:
        raise HTTPException(404, "Library game not found.")
    return record


def set_match(db, profile_id, record_id, entry_id, status):
    db.execute(text("BEGIN IMMEDIATE"))
    get_record(db, profile_id, record_id)
    if not db.scalar(select(WishlistEntry.id).filter_by(profile_id=profile_id, id=entry_id)):
        raise HTTPException(404, "Wishlist game not found.")
    if record_id in direct_links(db, profile_id) or db.scalar(select(LibraryMatch).filter_by(
            profile_id=profile_id, record_id=record_id, status="confirmed")):
        raise HTTPException(409, "Already matched. Undo the match or unlink the listing first.")
    decision = db.get(LibraryMatch, (profile_id, record_id, entry_id))
    if decision:
        decision.status = status
    else:
        db.add(LibraryMatch(profile_id=profile_id, record_id=record_id, entry_id=entry_id, status=status))


def remove_match(db, profile_id, record_id, entry_id):
    db.execute(delete(LibraryMatch).filter_by(profile_id=profile_id, record_id=record_id, entry_id=entry_id))


def merge(db, profile_id, record_id, other_id):
    if record_id == other_id:
        raise ValueError("Choose two different games.")
    db.execute(text("BEGIN IMMEDIATE"))
    get_record(db, profile_id, record_id)
    other = get_record(db, profile_id, other_id)
    links = direct_links(db, profile_id)
    targets = links[record_id] | links[other_id]
    decisions = {}
    for item in db.scalars(select(LibraryMatch).where(
            LibraryMatch.profile_id == profile_id, LibraryMatch.record_id.in_([record_id, other_id]))):
        if item.status == "confirmed":
            targets.add(item.entry_id)
            decisions[item.entry_id] = item.status
        else:
            decisions.setdefault(item.entry_id, item.status)
    if len(targets) > 1:
        raise HTTPException(409, "These games match different wishlist entries. Resolve the matches first.")
    db.execute(delete(LibraryMatch).where(LibraryMatch.profile_id == profile_id,
                                          LibraryMatch.record_id.in_([record_id, other_id])))
    for entry_id, status in decisions.items():
        db.add(LibraryMatch(profile_id=profile_id, record_id=record_id, entry_id=entry_id, status=status))
    db.execute(update(LibraryClaim).filter_by(profile_id=profile_id, record_id=other_id)
               .values(record_id=record_id))
    db.delete(other)


def change_claim(db, profile_id, claim_id, *, split=False):
    db.execute(text("BEGIN IMMEDIATE"))
    claim = db.scalar(select(LibraryClaim).filter_by(profile_id=profile_id, id=claim_id))
    if not claim:
        raise HTTPException(404, "Ownership claim not found.")
    record = get_record(db, profile_id, claim.record_id)
    remaining = db.scalar(select(LibraryClaim).filter_by(profile_id=profile_id, record_id=record.id)
                          .where(LibraryClaim.id != claim_id).order_by(LibraryClaim.id))
    if not remaining:
        if split:
            raise ValueError("This game is already separate.")
        db.delete(record)
        return
    if record.title == claim.title:
        record.title = remaining.title
    if split:
        separate = LibraryRecord(profile_id=profile_id, title=claim.title)
        db.add(separate)
        db.flush()
        claim.record_id = separate.id
    else:
        db.delete(claim)
