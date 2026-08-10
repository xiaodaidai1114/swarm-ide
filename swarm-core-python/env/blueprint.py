"""world.yaml → pydantic WorldBlueprint。配置驱动世界生成。

蓝图描述「世界长什么样 + 规则参数」，WorldState 据此生成地图/资源/agent。
保持字段精简：MVP 只需证明「LLM agent 被环境约束」，不为完备性堆参数。
"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, Field


class MetaCfg(BaseModel):
    name: str
    grid_size: tuple[int, int] = (12, 12)
    max_ticks: int = 200
    seed: int | None = None
    tick_name: str = "回合"          # 展示用：「每回合代表 6 小时」


class ZoneCfg(BaseModel):
    biome: str                       # coastline / jungle / mountain / lake ...
    ratio: float = 0.0               # generator=uniform 时按 ratio 切分格子
    walkable: bool = True
    ambient_temp: float = 22.0       # 该地形环境温度（影响体温漂移）


class TerrainCfg(BaseModel):
    generator: Literal["uniform"] = "uniform"
    zones: list[ZoneCfg] = Field(default_factory=list)


class ResourceCfg(BaseModel):
    kind: str                        # berry / fish / water / wood ...
    total: int                       # 全图总量
    renewable: bool = True
    decay_per_tick: float = 0.0
    regen_per_tick: float = 0.0
    spawn_biomes: list[str] = Field(default_factory=list)   # 空 = 任意 walkable 格
    per_cell_max: int = 5
    yield_per_gather: int = 1
    # 消耗 1 单位该资源（eat/drink）时的属性效果：{"hunger": -20} / {"thirst": -40}
    nutrition: dict[str, float] = Field(default_factory=dict)


class AgentTemplateCfg(BaseModel):
    controller: Literal["llm", "random"] = "random"
    background: str = "survivor"
    expertise: list[str] = Field(default_factory=list)      # combat / forage / healing / stamina
    count: int = 1
    spawn_pos: tuple[int, int] | None = None


class PhysiologyCfg(BaseModel):
    hunger_rate: float = 0.6
    thirst_rate: float = 0.9
    sleep_rate: float = 0.4
    starvation_damage: float = 1.5
    dehydration_damage: float = 2.0
    cold_damage: float = 0.6
    overheat_damage: float = 0.6
    bleed_rate: float = 0.8
    infection_damage: float = 1.0
    infection_sanity: float = 1.0
    sleep_debt_damage: float = 0.5
    sanity_decay_isolation: float = 0.2
    body_temp_min: float = 35.0
    body_temp_max: float = 39.0
    body_temp_drift: float = 0.3      # 每回合向环境温度靠拢的比例


class EventCfg(BaseModel):
    name: str
    # trigger: {"type":"night","probability":0.2} | {"type":"signal","min_level":2,"probability":0.05}
    trigger: dict
    # effects: {"target":"random_agent","health":-15,"injuries":["bleeding"]}
    #          {"target":"signal_builder","rescue":true}
    effects: dict


class WinConditionsCfg(BaseModel):
    extinction: bool = True
    individual_rescue: bool = True
    collective_rescue: bool = False
    max_ticks: int = 200
    reward: dict[str, float] = Field(
        default_factory=lambda: {"survive_tick": 0.1, "rescue": 100.0, "death": -50.0}
    )


class SystemsCfg(BaseModel):
    physiology: PhysiologyCfg = Field(default_factory=PhysiologyCfg)
    events: list[EventCfg] = Field(default_factory=list)


class WorldBlueprint(BaseModel):
    meta: MetaCfg
    terrain: TerrainCfg = Field(default_factory=TerrainCfg)
    resources: list[ResourceCfg] = Field(default_factory=list)
    agents: list[AgentTemplateCfg] = Field(default_factory=list)
    systems: SystemsCfg = Field(default_factory=SystemsCfg)
    win_conditions: WinConditionsCfg = Field(default_factory=WinConditionsCfg)


def load_blueprint(path: str | Path) -> WorldBlueprint:
    raw = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    return WorldBlueprint(**raw)
