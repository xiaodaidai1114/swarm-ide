"""WorldState —— HiveEnv 唯一深模块。

小公开接口（get_obs / legal_actions / materialize_action / apply_patch / is_done）
+ 大内部实现（grid / 资源稀疏 map / agent 状态 / 信号点 / 天气时间）。

设计约束（deep-module 原则）：
  - systems 只读 state、返回 list[StatePatch]，绝不直接改 state
  - engine 是唯一调 apply_patch 的地方 → 多系统不会竞态写
  - materialize_action 把「动作」翻译成「世界级物理后果」patches
    ——「不自嗨」第二道闸：动作效果由世界算，不是 LLM 嘴上说了算
"""
from __future__ import annotations

import random
from dataclasses import dataclass, field

from .blueprint import ResourceCfg, WorldBlueprint
from .patch import StatePatch

# ── 常量 ──
VISION_RADIUS = 3                                   # 观察半径（曼哈顿距离）
DIRECTIONS = {"N": (0, -1), "S": (0, 1), "E": (1, 0), "W": (-1, 0)}
TIME_PHASES = ["day", "dusk", "night", "dawn"]      # tick % 4 → 一天 4 回合
NIGHT_PHASES = {"dusk", "night"}
CLAMP_FIELDS = {"health", "hunger", "thirst", "sleep_debt", "sanity"}


# ── 数据契约 ──

@dataclass
class Action:
    agent_id: str
    name: str                  # move|eat|drink|gather|sleep|build_signal|call_rescue|attack|wait
    args: dict = field(default_factory=dict)
    valid: bool = True
    failure_reason: str | None = None


@dataclass
class AgentState:
    agent_id: str
    pos: tuple[int, int]
    facing: str = "S"
    health: float = 100.0
    hunger: float = 0.0
    thirst: float = 0.0
    sleep_debt: float = 0.0
    sanity: float = 100.0
    body_temp: float = 37.0
    inventory: dict[str, int] = field(default_factory=dict)
    injuries: list[str] = field(default_factory=list)
    diseases: list[str] = field(default_factory=list)
    alive: bool = True
    rescued: bool = False
    death_tick: int | None = None
    death_cause: str | None = None
    controller: str = "random"
    background: str = "survivor"
    expertise: tuple[str, ...] = ()
    last_action: Action | None = None
    last_action_result: dict | None = None           # {"ok": bool, "message": str}
    llm_history: list[dict] = field(default_factory=list)

    @property
    def active(self) -> bool:
        return self.alive and not self.rescued


@dataclass
class Observation:
    tick: int
    time_of_day: str
    weather: str
    self_status: dict
    self_pos: tuple[int, int]
    facing: str
    visible_cells: list[dict]
    other_agents_nearby: list[dict]
    legal_actions: list[str]
    last_action_result: dict | None


@dataclass
class ResourceStack:
    kind: str
    amount: int
    per_cell_max: int
    renewable: bool
    decay_per_tick: float
    regen_per_tick: float


@dataclass
class Cell:
    biome: str
    walkable: bool
    ambient_temp: float = 22.0


# ── 深模块 ──

class WorldState:
    def __init__(self, bp: WorldBlueprint, seed: int | None = None):
        self.bp = bp
        self.rng = random.Random(seed if seed is not None else (bp.meta.seed or 0))
        self._tick = 0
        self.weather = "clear"
        self.grid: list[list[Cell]] = []
        self.resources: dict[tuple[int, int], list[ResourceStack]] = {}
        self.agents: dict[str, AgentState] = {}
        self.signal_sites: dict[tuple[int, int], int] = {}
        self.winners: list[str] = []
        self._build_terrain()
        self._spawn_resources()

    # —— 派生属性 ——
    @property
    def tick(self) -> int:
        return self._tick

    @property
    def time_of_day(self) -> str:
        return TIME_PHASES[self._tick % len(TIME_PHASES)]

    @property
    def width(self) -> int:
        return self.bp.meta.grid_size[0]

    @property
    def height(self) -> int:
        return self.bp.meta.grid_size[1]

    def advance_tick(self) -> None:
        self._tick += 1

    # —— 读接口 ——
    def in_bounds(self, x: int, y: int) -> bool:
        return 0 <= x < self.width and 0 <= y < self.height

    def cell(self, x: int, y: int) -> Cell | None:
        if not self.in_bounds(x, y):
            return None
        return self.grid[y][x]

    def is_walkable(self, x: int, y: int) -> bool:
        c = self.cell(x, y)
        return bool(c and c.walkable)

    def agents_at(self, x: int, y: int) -> list[str]:
        return [a.agent_id for a in self.agents.values() if a.alive and a.pos == (x, y)]

    def resource_at(self, x: int, y: int) -> list[ResourceStack]:
        return self.resources.get((x, y), [])

    def ambient_temp(self, x: int, y: int) -> float:
        c = self.cell(x, y)
        base = c.ambient_temp if c else 22.0
        phase = self.time_of_day
        if phase == "night":
            base -= 6
        elif phase == "dusk":
            base -= 3
        elif phase == "dawn":
            base -= 4
        if self.weather == "storm":
            base -= 3
        elif self.weather == "rain":
            base -= 1
        return base

    def _resource_cfg(self, kind: str) -> ResourceCfg | None:
        return next((r for r in self.bp.resources if r.kind == kind), None)

    def legal_actions(self, agent_id: str) -> list[str]:
        a = self.agents[agent_id]
        if not a.active:
            return []
        acts = ["wait", "move", "sleep", "build_signal"]
        if any(k != "water" and v > 0 for k, v in a.inventory.items()):
            acts.append("eat")
        if a.inventory.get("water", 0) > 0 or any(s.kind == "water" for s in self.resource_at(*a.pos)):
            acts.append("drink")
        if any(s.amount > 0 for s in self.resource_at(*a.pos)):
            acts.append("gather")
        if self.signal_sites.get(a.pos, 0) >= 1:
            acts.append("call_rescue")
        if any(o != agent_id for o in self.agents_at(*a.pos)):
            acts.append("attack")
        return acts

    def get_obs(self, agent_id: str) -> Observation:
        a = self.agents[agent_id]
        ax, ay = a.pos
        visible: list[dict] = []
        for dy in range(-VISION_RADIUS, VISION_RADIUS + 1):
            for dx in range(-VISION_RADIUS, VISION_RADIUS + 1):
                if abs(dx) + abs(dy) > VISION_RADIUS:
                    continue
                x, y = ax + dx, ay + dy
                if not self.in_bounds(x, y):
                    continue
                c = self.cell(x, y)
                visible.append({
                    "x": x, "y": y, "terrain": c.biome, "walkable": c.walkable,
                    "resources": {s.kind: s.amount for s in self.resource_at(x, y)},
                    "agents": [o for o in self.agents_at(x, y) if o != agent_id],
                })
        nearby = []
        for oid, o in self.agents.items():
            if oid == agent_id or not o.alive:
                continue
            ox, oy = o.pos
            if abs(ox - ax) + abs(oy - ay) <= VISION_RADIUS:
                nearby.append({"agent_id": oid, "background": o.background, "pos": [ox, oy]})
        return Observation(
            tick=self._tick,
            time_of_day=self.time_of_day,
            weather=self.weather,
            self_status={
                "health": a.health, "hunger": a.hunger, "thirst": a.thirst,
                "sleep_debt": a.sleep_debt, "sanity": a.sanity, "body_temp": a.body_temp,
                "inventory": dict(a.inventory),
                "injuries": list(a.injuries), "diseases": list(a.diseases),
            },
            self_pos=a.pos,
            facing=a.facing,
            visible_cells=visible,
            other_agents_nearby=nearby,
            legal_actions=self.legal_actions(agent_id),
            last_action_result=a.last_action_result,
        )

    # —— 动作物理化（「不自嗨」第二道闸）——
    def materialize_action(self, a: Action) -> list[StatePatch]:
        if not a.valid:
            return []                          # 仲裁已判失败（冲突），尊重结果
        agent = self.agents.get(a.agent_id)
        if agent is None or not agent.active:
            a.valid = False
            a.failure_reason = "inactive"
            return []
        name = a.name
        if name == "wait":
            return []

        if name == "move":
            d = a.args.get("direction", "S")
            dx, dy = DIRECTIONS.get(d, (0, 1))
            nx, ny = agent.pos[0] + dx, agent.pos[1] + dy
            if not self.in_bounds(nx, ny) or not self.is_walkable(nx, ny):
                a.valid = False
                a.failure_reason = f"无法移动到 ({nx},{ny})：越界或地形不可通行"
                return [StatePatch("global", "event", "trigger_event",
                                   {"name": "move_blocked", "who": a.agent_id, "to": [nx, ny]}, "action")]
            return [
                StatePatch(a.agent_id, "pos", "set", (nx, ny), "action"),
                StatePatch(a.agent_id, "facing", "set", d, "action"),
            ]

        if name == "eat":
            item = a.args.get("item")
            if not item:
                item = next((k for k, v in agent.inventory.items() if k != "water" and v > 0), None)
            if not item or agent.inventory.get(item, 0) <= 0:
                a.valid = False
                a.failure_reason = f"背包里没有可吃的 {item or '食物'}"
                return []
            rc = self._resource_cfg(item)
            patches = [StatePatch(a.agent_id, f"inventory.{item}", "add", -1, "action")]
            for stat, delta in (rc.nutrition if rc else {}).items():
                patches.append(StatePatch(a.agent_id, stat, "add", delta, "action"))
            return patches

        if name == "drink":
            if agent.inventory.get("water", 0) > 0:
                return [
                    StatePatch(a.agent_id, "inventory.water", "add", -1, "action"),
                    StatePatch(a.agent_id, "thirst", "add", -40, "action"),
                ]
            ws = next((s for s in self.resource_at(*agent.pos) if s.kind == "water" and s.amount > 0), None)
            if ws:
                return [
                    StatePatch(f"cell_{agent.pos[0]}_{agent.pos[1]}", "resource.water", "add", -1, "action"),
                    StatePatch(a.agent_id, "thirst", "add", -40, "action"),
                ]
            a.valid = False
            a.failure_reason = "附近没有可饮用的水"
            return []

        if name == "gather":
            gs = next((s for s in self.resource_at(*agent.pos) if s.amount > 0), None)
            if not gs:
                a.valid = False
                a.failure_reason = "当前格没有可采集的资源"
                return []
            rc = self._resource_cfg(gs.kind)
            yld = (rc.yield_per_gather if rc else 1)
            if "forage" in agent.expertise:
                yld = int(yld * 1.5)
            yld = max(1, min(yld, gs.amount))
            return [
                StatePatch(f"cell_{agent.pos[0]}_{agent.pos[1]}", f"resource.{gs.kind}", "add", -yld, "action"),
                StatePatch(a.agent_id, f"inventory.{gs.kind}", "add", yld, "action"),
            ]

        if name == "sleep":
            hours = a.args.get("hours", 4)
            return [StatePatch(a.agent_id, "sleep_debt", "add", -float(hours) * 10, "action")]

        if name == "build_signal":
            return [StatePatch(f"cell_{agent.pos[0]}_{agent.pos[1]}", "signal", "add", 1, "action")]

        if name == "call_rescue":
            # 救援成败由 EventSystem 按概率判定；动作本身只发意图事件
            return [StatePatch("global", "event", "trigger_event",
                               {"name": "rescue_attempt", "who": a.agent_id, "pos": list(agent.pos)}, "action")]

        if name == "attack":
            target = a.args.get("target")
            others = [o for o in self.agents_at(*agent.pos) if o != a.agent_id]
            if not target or target not in others:
                a.valid = False
                a.failure_reason = "该格没有可攻击的目标"
                return []
            base = 8 + (5 if "combat" in agent.expertise else 0)
            return [
                StatePatch(target, "health", "add", -base, "action"),
                StatePatch(a.agent_id, "health", "add", -2, "action"),
                StatePatch("global", "event", "trigger_event",
                           {"name": "agent_attacked", "attacker": a.agent_id,
                            "target": target, "damage": base}, "action"),
            ]

        a.valid = False
        a.failure_reason = f"未知动作 {name}"
        return []

    # —— 写接口（仅 engine 调）——
    def apply_patch(self, p: StatePatch) -> bool:
        if p.op == "trigger_event":
            return False                                  # 不改 state；广播交给 sink
        agent = self.agents.get(p.target)
        if agent is not None:
            return self._apply_agent(agent, p)
        xy = p.cell_xy()
        if xy is not None:
            return self._apply_cell(xy, p)
        if p.target == "global":
            if p.field == "weather" and p.op == "set":
                self.weather = p.value
                return True
            if p.field == "winner" and p.op == "add":
                if p.value not in self.winners:
                    self.winners.append(p.value)
                return True
            return False
        return False

    def apply_patches(self, ps: list[StatePatch]) -> list[bool]:
        return [self.apply_patch(p) for p in ps]

    def _apply_agent(self, agent: AgentState, p: StatePatch) -> bool:
        f = p.field
        if "." in f:
            head, sub = f.split(".", 1)
            if head == "inventory":
                if p.op == "remove":
                    agent.inventory.pop(sub, None)
                else:
                    agent.inventory[sub] = max(0, agent.inventory.get(sub, 0) + p.value)
                return True
            return False
        if f in CLAMP_FIELDS:
            cur = getattr(agent, f)
            new = cur + p.value if p.op == "add" else p.value
            setattr(agent, f, max(0.0, min(100.0, new)))
            return True
        if f == "body_temp":
            agent.body_temp = (agent.body_temp + p.value) if p.op == "add" else p.value
            return True
        if f in ("injuries", "diseases"):
            lst = agent.injuries if f == "injuries" else agent.diseases
            if p.op == "add" and p.value not in lst:
                lst.append(p.value)
            elif p.op == "remove" and p.value in lst:
                lst.remove(p.value)
            return True
        if f == "alive" and p.op == "set":
            agent.alive = bool(p.value)
            if not agent.alive and agent.death_tick is None:
                agent.death_tick = self._tick
            return True
        if f == "rescued" and p.op == "set":
            agent.rescued = bool(p.value)
            if agent.rescued and agent.death_tick is None:
                agent.death_tick = self._tick
            return True
        if f == "death_cause" and p.op == "set":
            agent.death_cause = p.value
            return True
        if f == "pos" and p.op == "set":
            agent.pos = tuple(p.value)
            return True
        if f == "facing" and p.op == "set":
            agent.facing = p.value
            return True
        return False

    def _apply_cell(self, xy: tuple[int, int], p: StatePatch) -> bool:
        x, y = xy
        if p.field == "signal" and p.op in ("add", "set"):
            cur = self.signal_sites.get((x, y), 0)
            self.signal_sites[(x, y)] = cur + p.value if p.op == "add" else p.value
            return True
        if p.field.startswith("resource."):
            kind = p.field.split(".", 1)[1]
            stacks = self.resources.get((x, y), [])
            st = next((s for s in stacks if s.kind == kind), None)
            if st is None:
                rc = self._resource_cfg(kind)
                st = ResourceStack(kind, 0, (rc.per_cell_max if rc else 5),
                                   (rc.renewable if rc else True), 0, 0)
                self.resources.setdefault((x, y), []).append(st)
            st.amount = (st.amount + p.value) if p.op == "add" else p.value
            st.amount = max(0, min(st.amount, st.per_cell_max))
            return True
        return False

    # —— 终局判定 ——
    def is_done(self) -> tuple[bool, dict]:
        active = [a for a in self.agents.values() if a.active]
        if not active:
            all_dead = all(not a.alive for a in self.agents.values())
            if all_dead and not self.winners:
                cond = "extinction"
            elif len(self.winners) >= len(self.agents):
                cond = "collective_rescue"
            else:
                cond = "individual_rescue"
            return True, self._summary(cond)
        if self._tick >= self.bp.win_conditions.max_ticks:
            return True, self._summary("timeout")
        return False, {}

    def _summary(self, cond: str) -> dict:
        return {
            "win_condition": cond,
            "tick": self._tick,
            "winners": list(self.winners),
            "alive": [a.agent_id for a in self.agents.values() if a.alive and not a.rescued],
            "dead": [{"id": a.agent_id, "cause": a.death_cause}
                     for a in self.agents.values() if not a.alive],
        }

    def snapshot(self) -> dict:
        return {
            "tick": self._tick, "time_of_day": self.time_of_day, "weather": self.weather,
            "agents": {
                a.agent_id: {
                    "pos": list(a.pos), "health": a.health, "hunger": a.hunger, "thirst": a.thirst,
                    "alive": a.alive, "rescued": a.rescued, "controller": a.controller,
                } for a in self.agents.values()
            },
        }

    # —— 世界生成 ——
    def _build_terrain(self) -> None:
        w, h = self.width, self.height
        self.grid = [[Cell("jungle", True, 22.0) for _ in range(w)] for _ in range(h)]
        zones = self.bp.terrain.zones
        if not zones:
            return
        cells = [(x, y) for y in range(h) for x in range(w)]
        self.rng.shuffle(cells)
        total = len(cells)
        idx = 0
        for z in zones:
            n = int(round(z.ratio * total))
            for _ in range(n):
                if idx >= total:
                    break
                x, y = cells[idx]
                idx += 1
                self.grid[y][x] = Cell(z.biome, z.walkable, z.ambient_temp)

    def _spawn_resources(self) -> None:
        for rc in self.bp.resources:
            cand = [(x, y) for y in range(self.height) for x in range(self.width)
                    if self.is_walkable(x, y)
                    and (not rc.spawn_biomes or self.cell(x, y).biome in rc.spawn_biomes)]
            if not cand:
                continue
            self.rng.shuffle(cand)
            remaining = rc.total
            for (x, y) in cand:
                if remaining <= 0:
                    break
                put = min(rc.per_cell_max, remaining)
                self.resources.setdefault((x, y), []).append(
                    ResourceStack(rc.kind, put, rc.per_cell_max,
                                  rc.renewable, rc.decay_per_tick, rc.regen_per_tick))
                remaining -= put

    def spawn_agents(self) -> None:
        idx = 0
        for tmpl in self.bp.agents:
            for _ in range(tmpl.count):
                aid = f"agent_{idx}"
                idx += 1
                pos = tmpl.spawn_pos if tmpl.spawn_pos else self._random_spawn()
                self.agents[aid] = AgentState(
                    agent_id=aid, pos=tuple(pos), facing="S",
                    controller=tmpl.controller, background=tmpl.background,
                    expertise=tuple(tmpl.expertise),
                )

    def _random_spawn(self) -> tuple[int, int]:
        walkable = [(x, y) for y in range(self.height) for x in range(self.width) if self.is_walkable(x, y)]
        return self.rng.choice(walkable) if walkable else (0, 0)
