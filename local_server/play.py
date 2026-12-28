"""Grid and path rules for the recovered Cocos map."""

import heapq
import json
from contextlib import closing

from resources import Resources


def load_grid(root, map_id):
    with closing(Resources(root)) as resources:
        manifest = json.loads(resources.bundle)
        bundle = next(info for info in manifest["base_bundles"]["bundles"] if info["bundle"] == "map")
        raw, _ = resources.get(f"/remote/map/bundle.{bundle['ver']}.json", "")
        uuid, version, _ = json.loads(raw)[f"{map_id}/chunkdata"]
        raw, _ = resources.get(f"/remote/map/import/{uuid[:2]}/{uuid}.{version}.json", "")
    data = json.loads(raw)[5][0][2]
    return tuple(bytes(column) for column in data["pathpoints"])


def find_path(grid, start, goal, *, within=0):
    def walkable(x, y):
        return 0 <= x < len(grid) and 0 <= y < len(grid[x]) and grid[x][y] & 1

    def estimate(x, y):
        dx, dy = max(0, abs(goal[0] - x) - int(within)), max(0, abs(goal[1] - y) - int(within))
        return max(dx, dy) * 100000 + min(dx, dy) * 41421

    if within == 0 and not walkable(*goal):
        raise ValueError("目标位置不可通行")
    # The original graph allows all eight neighbors, with step costs 1 and 1.41421.
    steps = ((-1, 0), (1, 0), (0, -1), (0, 1),
             (-1, -1), (1, -1), (-1, 1), (1, 1))
    pending = [(estimate(*start), 0, start)]
    cost = {start: 0}
    previous = {}
    while pending:
        _, distance, current = heapq.heappop(pending)
        if (goal[0]-current[0])**2 + (goal[1]-current[1])**2 <= within**2:
            path = []
            while current != start:
                path.append(list(current))
                current = previous[current]
            return path[::-1]
        if distance != cost[current]:
            continue
        x, y = current
        for dx, dy in steps:
            step = x + dx, y + dy
            if not walkable(*step):
                continue
            new_cost = distance + (141421 if dx and dy else 100000)
            if step not in cost or new_cost < cost[step]:
                cost[step] = new_cost
                previous[step] = current
                heapq.heappush(pending, (new_cost + estimate(*step), new_cost, step))
    raise ValueError("目标位置没有可达路线")
