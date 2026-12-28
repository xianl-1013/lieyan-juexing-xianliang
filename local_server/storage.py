"""Personal warehouse for the 209018 BagStorePanel and local clients."""

from contextlib import closing


BAG = 0
WAREHOUSE = 2
MAX_AMOUNT = 2**31 - 1  # SPlayerItem.itemAmount uses Message_Int.


def initialize(db):
    db.execute("""
        CREATE TABLE IF NOT EXISTS warehouse (
            player INTEGER NOT NULL REFERENCES roles(id),
            item INTEGER NOT NULL,
            amount INTEGER NOT NULL CHECK(amount > 0),
            PRIMARY KEY(player, item)
        )
    """)


def _transfer(world, account, player, source, destination, stacks):
    if type(source) is not int or type(destination) is not int:
        raise ValueError("物品位置无效")
    if (source, destination) == (BAG, WAREHOUSE):
        src, dst, capacity = "inventory", "warehouse", world.warehouse_capacity
    elif (source, destination) == (WAREHOUSE, BAG):
        src, dst, capacity = "warehouse", "inventory", world.bag_capacity
    else:
        raise ValueError("请选择背包和仓库之间的存取方向")

    with closing(world._connect()) as db, db:
        db.execute("BEGIN IMMEDIATE")
        role = world._entered_role(db, account, player)
        occupied = db.execute(f"SELECT COUNT(*) FROM {dst} WHERE player=?", (player,)).fetchone()[0]
        for item, requested, expected in stacks:
            row = db.execute(f"SELECT amount FROM {src} WHERE player=? AND item=?", (player, item)).fetchone()
            if row is None or expected is not None and row[0] != expected:
                raise ValueError("来源物品数量已变化，请刷新后重试")
            available = row[0]
            quantity = available if requested is None else requested
            if quantity > available:
                raise ValueError("物品数量不足")
            target = db.execute(f"SELECT amount FROM {dst} WHERE player=? AND item=?", (player, item)).fetchone()
            if target is None:
                if occupied >= capacity:
                    raise ValueError("目标空间已满")
                db.execute(f"INSERT INTO {dst}(player,item,amount) VALUES(?,?,?)", (player, item, quantity))
                occupied += 1
            else:
                if target[0] + quantity > MAX_AMOUNT:
                    raise ValueError("目标物品数量已达上限")
                db.execute(f"UPDATE {dst} SET amount=amount+? WHERE player=? AND item=?", (quantity, player, item))
            if quantity == available:
                db.execute(f"DELETE FROM {src} WHERE player=? AND item=?", (player, item))
            else:
                db.execute(f"UPDATE {src} SET amount=amount-? WHERE player=? AND item=?", (quantity, player, item))
        return world._play_state(db, role)


def transfer(world, account, player, source, destination, item, amount, expected_amount):
    """Move a local client's selected quantity with an optimistic count check."""
    if type(item) is not int or not 0 < item <= MAX_AMOUNT:
        raise ValueError("物品编号无效")
    if any(type(n) is not int or not 0 < n <= MAX_AMOUNT for n in (amount, expected_amount)):
        raise ValueError("物品数量无效")
    return _transfer(world, account, player, source, destination, [(item, amount, expected_amount)])


def move_items(world, account, player, source, destination, uids):
    """IBag.moveItems moves whole stacks; BagStoreFunc sends up to 100 UIDs."""
    if not isinstance(uids, list) or not 1 <= len(uids) <= 100:
        raise ValueError("请选择 1 至 100 叠物品")
    prefix = "2:" if source == WAREHOUSE else ""
    items = set()
    for uid in uids:
        if not isinstance(uid, str) or not uid.startswith(prefix):
            raise ValueError("物品编号无效")
        digits = uid[len(prefix):]
        if not 1 <= len(digits) <= 10 or not digits.isascii() or not digits.isdecimal() or digits[0] == "0":
            raise ValueError("物品编号无效")
        item = int(digits)
        if item > MAX_AMOUNT or item in items:
            raise ValueError("物品编号无效或重复")
        items.add(item)
    return _transfer(world, account, player, source, destination, [(item, None, None) for item in items])
