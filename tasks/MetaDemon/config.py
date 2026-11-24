# This Python file uses the following encoding: utf-8
# @author runhey
# github https://github.com/runhey

from pydantic import BaseModel, ValidationError, validator, Field, field_validator
from pydantic import Field, BaseModel, model_validator, model_serializer, ValidationError
from enum import Enum
from typing import Any, Dict

from module.logger import logger
from tasks.Component.config_scheduler import Scheduler
from tasks.Component.SwitchSoul.switch_soul_config import SwitchSoulConfig
from tasks.Component.config_base import ConfigBase, dynamic_hide


class DefaultStrategy(ConfigBase):
    # 1 是高于阈值选这个阵容 2是低于这个阈值选这个阵容
    md_preset_group_team_default_1: str = Field(default='1,1', description='md_preset_group_team_default_1_help')
    md_preset_group_team_default_2: str = Field(default='1,1', description='md_preset_group_team_default_2_help')

    # fff = dynamic_hide('md_match_names')


class Strategy(ConfigBase):
    # 匹配的式神中文名字
    md_match_names: str = Field(default='御撰津')
    # 选哪一个预设组
    md_preset_group_team_1: str = Field(default='1,1')
    md_preset_group_team_2: str = Field(default='1,1')

    def is_valid(self):
        return self.md_match_names != "" and self.md_match_names is not None

    @classmethod
    def parse_names(cls, names: str) -> list[str]:
        names = names.replace('，', ',').replace(' ', '')
        try:
            return names.split(',')
        except Exception as e:
            logger.error(f'parse_names error: {e}')
            raise e

    @classmethod
    def parse_group_team(cls, team: str) -> list[int]:
        team = team.replace('，', ',').replace(' ', '')
        team = ''.join([c for c in team if c.isdigit() or c == ','])
        try:
            result = [int(i) for i in team.split(',')]
            if len(result) != 2:
                raise Exception('group team length is not 2')
            if result[0] < 0 and result[1] < 0:
                raise Exception('group team is not valid')
            # group 不能小于1 和大于 7
            if result[0] < 1 or result[0] > 7:
                raise Exception('group is not valid')
            # team 不能小于1 和大于 5
            if result[1] < 1 or result[1] > 5:
                raise Exception('team is not valid')
            return result
        except Exception as e:
            logger.error(f'group team string: {team}')
            logger.error(f'parse_team error: {e}')
            raise e

    @classmethod
    def parse_all(cls, data: list['Strategy']) -> dict[str, list[int]]:
        result = {}
        for item in data:
            value = item.parse_group_team(item.md_preset_group_team_1) \
                    + item.parse_group_team(item.md_preset_group_team_2)
            for name in cls.parse_names(item.md_match_names):
                result[name] = value
        return result


class ShareStar(str, Enum):
    """旧的下拉单选值，只用于配置迁移（现在改成了逐星复选框）"""
    ALL = 'all'          # 1-6 星都分享
    STAR_1_4 = '1-4'     # 只召唤并分享 1-4 星（从2星起）
    STAR_3_4 = '3-4'     # 只召唤并分享 3/4 星
    STAR_5_6 = '5-6'     # 只分享 5/6 星


# 旧单选值 -> 逐星多选集合
LEGACY_SHARE_STARS: dict[str, set[int]] = {
    ShareStar.ALL.value: {1, 2, 3, 4, 5, 6},
    ShareStar.STAR_1_4.value: {1, 2, 3, 4},
    ShareStar.STAR_3_4.value: {3, 4},
    ShareStar.STAR_5_6.value: {5, 6},
}


class ShareConfig(ConfigBase):
    """把召唤出来的鬼王分享给指定玩家"""
    enable: bool = Field(default=False, description='md_share_enable_help')
    # 好友昵称，中英文逗号、空格分隔，例如： "我的小号,好友B"
    friends: str = Field(default='', description='md_share_friends_help')
    # YYS-md-star-multi: 逐星多选（任意组合）。
    # OASX 的控件类型只有 boolean/integer/number/string/enum/date_time/time(_delta)，
    # 没有「多选下拉」：list[ShareStar] 走 API 只会得到 type:"array" 且没有 enumEnum
    # （$ref 藏在 items 里，merge_value 取不到），前端渲染不出来。
    # 所以用 6 个复选框表达多选，这已经是前端能画出的真·多选。
    share_star_1: bool = Field(default=False, description='md_share_star_1_help')
    share_star_2: bool = Field(default=False, description='md_share_star_2_help')
    share_star_3: bool = Field(default=False, description='md_share_star_3_help')
    share_star_4: bool = Field(default=False, description='md_share_star_4_help')
    # 默认勾 5/6，与旧 share_star=5-6 的默认值一致
    share_star_5: bool = Field(default=True, description='md_share_star_5_help')
    share_star_6: bool = Field(default=True, description='md_share_star_6_help')
    # “只召唤并分享”模式下，两次运行之间的间隔（分钟）
    interval: int = Field(default=5, ge=1, le=180, description='md_share_interval_help')
    # 最长运行次数：每天（服务器日）成功分享的最大次数，0=不限；达到后不再每 interval 分钟运行
    max_runs: int = Field(default=0, ge=0, le=999, description='md_share_max_runs_help')

    def parse_friends(self) -> list[str]:
        friends = self.friends.replace('，', ',').replace(' ', '')
        return [f for f in friends.split(',') if f]

    @property
    def stars(self) -> set[int]:
        """选中的星级集合（可能为空 = 什么都不分享）"""
        return {n for n in range(1, 7) if getattr(self, f'share_star_{n}')}


class MetaDemonConfig(ConfigBase):
    meta_crafting_card: bool = Field(default=True, description='craft_essence_help')
    auto_tea: bool = Field(default=False, description='auto_tea_help')
    auto_shared_boss: bool = Field(default=True, description='auto_shared_boss_help')
    # YYS-md-star14 -> YYS-md-star-battle: 「只打 1-4 星」的布尔开关已拆成逐星多选（打手侧）。
    # 上供侧（md_share.share_star_1..6）与打手侧（battle_star_1..6）是两套独立配置：
    # 同一个号只会有一个模式生效（only_summon_and_share 决定走哪套），互不干扰。
    battle_star_1: bool = Field(default=True, description='md_battle_star_1_help')
    battle_star_2: bool = Field(default=True, description='md_battle_star_2_help')
    battle_star_3: bool = Field(default=True, description='md_battle_star_3_help')
    battle_star_4: bool = Field(default=True, description='md_battle_star_4_help')
    battle_star_5: bool = Field(default=True, description='md_battle_star_5_help')
    battle_star_6: bool = Field(default=True, description='md_battle_star_6_help')
    # YYS-md-damage-boost: 打 5/6 星鬼王前把「2.5倍伤害」校正到这个状态
    high_star_damage_boost: bool = Field(default=False, description='md_high_star_damage_boost_help')
    md_fatigue_summon_first: bool = Field(default=True, description='md_fatigue_summon_first_help')
    # extreme_notify: bool = Field(default=False, description='extreme_notify_help')
    md_strategy_count: int = Field(default=0, ge=0, description='md_strategy_count_help')
    md_use_strategy: bool = Field(default=False, description='md_use_strategy_help')
    # 只召唤并分享鬼王，不自己战斗
    only_summon_and_share: bool = Field(default=False, description='md_only_summon_and_share_help')
    # 打手模式：没有鬼王可打时，每隔多少分钟再检查一次是否被分享/有无新鬼王
    shared_check_interval: int = Field(default=5, ge=1, le=180, description='md_shared_check_interval_help')
    # 打手模式：每天（服务器日）最多打掉多少个鬼王，0=不限；达到后休息到次日服务器刷新
    max_demons: int = Field(default=0, ge=0, le=999, description='md_max_demons_help')
    # 打手模式：疲劳度达到该值时暂停并推送通知（0=不启用），等手动打6星降疲劳/自然恢复后继续
    pause_exhaustion: int = Field(default=0, ge=0, le=150, description='md_pause_exhaustion_help')

    @field_validator('auto_tea', mode='after')
    @classmethod
    def to_false(cls, v):
        return False

    @property
    def battle_stars(self) -> set[int]:
        """打手侧勾选的星级集合（全 True = 不限星级，等价旧 only_star_1_4=False）"""
        return {n for n in range(1, 7) if getattr(self, f'battle_star_{n}')}

    @field_validator('md_strategy_count', mode='after')
    @classmethod
    def validator_strategy_count(cls, v):
        if v < 0:
            return 0
        return v


class MetaDemon(ConfigBase):
    scheduler: Scheduler = Field(default_factory=Scheduler)
    switch_soul: SwitchSoulConfig = Field(default_factory=SwitchSoulConfig)
    meta_demon_config: MetaDemonConfig = Field(default_factory=MetaDemonConfig)
    md_default_strategy: DefaultStrategy = Field(default_factory=DefaultStrategy)
    md_share: ShareConfig = Field(default_factory=ShareConfig)
    md_strategies: list[Strategy] = None

    @model_validator(mode='before')
    @classmethod
    def validator_all(cls, v: dict) -> Any:
        md_share = v.get('md_share')
        if isinstance(md_share, dict):
            # 兼容旧字段 md_share.only_star56 -> md_share.share_star
            if 'only_star56' in md_share:
                if 'share_star' not in md_share:
                    md_share['share_star'] = '5-6' if md_share['only_star56'] else 'all'
                md_share.pop('only_star56', None)
            # YYS-md-star-multi: 旧的单选下拉 share_star -> 6 个逐星复选框
            legacy = md_share.pop('share_star', None)
            if legacy is not None and not any(f'share_star_{n}' in md_share for n in range(1, 7)):
                sel = LEGACY_SHARE_STARS.get(str(legacy), LEGACY_SHARE_STARS[ShareStar.STAR_5_6.value])
                # 必须 6 个全写：只把勾上的置 True 的话，没勾的会吃到默认值（5/6 默认 True）
                for n in range(1, 7):
                    md_share[f'share_star_{n}'] = n in sel

            # YYS-md-star-battle: 旧的「只打 1-4 星」开关 -> 打手侧逐星多选
            md_config = v.get('meta_demon_config')
            if isinstance(md_config, dict) and 'only_star_1_4' in md_config:
                if not any(f'battle_star_{n}' in md_config for n in range(1, 7)):
                    sel = {1, 2, 3, 4} if md_config['only_star_1_4'] else set(range(1, 7))
                    for n in range(1, 7):
                        md_config[f'battle_star_{n}'] = n in sel
                md_config.pop('only_star_1_4', None)

        strategy_count = v.get('meta_demon_config', {}).get('md_strategy_count', 1)

        def validator_list(list_name, data, item_type=None, list_size=1):
            if list_name not in data:
                data[list_name] = []

            remove_keys = []
            for key, value in data.items():
                if list_name == key or list_name not in key:
                    continue
                try:
                    item = item_type(**value)
                    if item.is_valid():
                        data[list_name].append(item)
                    remove_keys.append(key)
                except ValidationError as e:
                    pass
                except TypeError as e:
                    pass

            for key in remove_keys:
                del data[key]

            if item_type is not None:
                current_list = data[list_name]
                current_length = len(current_list)
                if current_length < list_size:
                    num_to_add = list_size - current_length
                    new_elements = [item_type() for _ in range(num_to_add)]
                    data[list_name].extend(new_elements)
                elif current_length > list_size:
                    data[list_name] = data[list_name][:list_size]

        validator_list('md_strategies', v, Strategy, strategy_count)

        return v

    @model_serializer()
    def serializer_model(self, value: Any) -> Dict[str, Any]:
        properties = self.__dict__
        data = {}

        def v_dump(v):
            try:
                return v.model_dump()
            except AttributeError as e:
                logger.error(e)
                return v

        for key, value in properties.items():
            if isinstance(value, list):
                for index, v in enumerate(value):
                    data[f'{key}_{index + 1}'] = v_dump(v)
            else:
                data[key] = v_dump(value)
        return data


if __name__ == '__main__':
    ff = MetaDemon()
    ff.model_dump()
