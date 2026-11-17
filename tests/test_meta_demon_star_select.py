"""超鬼王「逐星多选」的回归用例：上供侧 md_share.share_star_1..6 与打手侧 battle_star_1..6 各自独立。

覆盖：
1. 旧配置迁移：share_star(all/1-4/3-4/5-6) 与 only_star_1_4(bool)；
2. 两套集合互不干扰，active_star_plan 按模式选对的那套；
3. 分享侧 share_star_ok / 打手侧 own_boss_star_ok 的判定；
4. detect_eye_cards 只靠星点行数亮橙 pip 能否数出星级（合成图，不依赖实机素材）。

不依赖设备/游戏，直接 `python3 tests/test_meta_demon_star_select.py` 也能跑。
"""
import sys
import types
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import numpy as np

from tasks.MetaDemon.config import MetaDemon
from tasks.MetaDemon.script_task import ScriptTask, Star56

ALL = {1, 2, 3, 4, 5, 6}


def md(battle=None, share=None, legacy_share=None, legacy_oss=None,
       only_summon_and_share=False, share_enable=True):
    """按旧字段或新字段构造配置。"""
    cfg = {'only_summon_and_share': only_summon_and_share}
    if legacy_oss is not None:
        cfg['only_star_1_4'] = legacy_oss
    if battle is not None:
        cfg.update({f'battle_star_{n}': (n in battle) for n in range(1, 7)})
    md_share = {'enable': share_enable}
    if legacy_share:
        md_share['share_star'] = legacy_share
    if share is not None:
        md_share.update({f'share_star_{n}': (n in share) for n in range(1, 7)})
    return MetaDemon(meta_demon_config=cfg, md_share=md_share)


class FakeTask:
    """只带上被测方法需要的类属性与依赖，避免真的去连设备。"""
    ALL_STARS = Star56.ALL_STARS
    LOW_STARS = Star56.LOW_STARS
    HIGH_STARS = Star56.HIGH_STARS
    EYE_PANEL_X = Star56.EYE_PANEL_X
    EYE_PIP_Y = Star56.EYE_PIP_Y
    EYE_PIP_MIN_RUN = Star56.EYE_PIP_MIN_RUN
    EYE_PIP_COL_GAP = Star56.EYE_PIP_COL_GAP
    EYE_PIP_SLOT = Star56.EYE_PIP_SLOT
    active_star_plan = ScriptTask.active_star_plan
    share_star_ok = ScriptTask.share_star_ok
    own_boss_star_ok = ScriptTask.own_boss_star_ok
    detect_eye_cards = Star56.detect_eye_cards

    def __init__(self, meta, last_star=0, star56=False):
        self.config = types.SimpleNamespace(meta_demon=meta)
        self._last_summon_star = last_star
        self._star56 = star56

    def is_star56(self):
        return self._star56


# ------------------------------------------------------------------ 迁移

def test_legacy_share_star_migrates_to_checkboxes():
    assert md(legacy_share='all').md_share.stars == ALL
    assert md(legacy_share='1-4').md_share.stars == {1, 2, 3, 4}
    assert md(legacy_share='3-4').md_share.stars == {3, 4}
    assert md(legacy_share='5-6').md_share.stars == {5, 6}
    assert md(legacy_share='bogus').md_share.stars == {5, 6}


def test_legacy_only_star_1_4_migrates_to_battle_checkboxes():
    assert md(legacy_oss=True).meta_demon_config.battle_stars == {1, 2, 3, 4}
    assert md(legacy_oss=False).meta_demon_config.battle_stars == ALL
    # 迁移后旧字段不能残留，否则 GUI/序列化会分裂
    assert 'only_star_1_4' not in md(legacy_oss=True).model_dump()['meta_demon_config']
    assert 'share_star' not in md(legacy_share='3-4').model_dump()['md_share']


def test_migration_overrides_defaults_for_unselected_stars():
    # share 的 5/6 默认 True、battle 的全默认 True：迁移必须把没勾的显式置 False
    m = md(legacy_share='3-4', legacy_oss=True)
    assert m.md_share.share_star_5 is False and m.md_share.share_star_6 is False
    assert m.meta_demon_config.battle_star_5 is False and m.meta_demon_config.battle_star_6 is False
    assert m.meta_demon_config.battle_star_1 is True


def test_defaults_keep_old_behaviour():
    d = MetaDemon()
    assert d.md_share.stars == {5, 6}                       # 旧 share_star 默认 5-6
    assert d.meta_demon_config.battle_stars == ALL          # 旧 only_star_1_4=False = 什么都打


# --------------------------------------------------- 两套配置互不干扰

def test_battle_and_share_selections_are_independent():
    m = md(battle={2, 3}, share={5, 6}, only_summon_and_share=True, share_enable=True)
    assert m.meta_demon_config.battle_stars == {2, 3}
    assert m.md_share.stars == {5, 6}


def test_plan_uses_share_stars_in_summon_and_share_mode():
    m = md(battle={2}, share={3, 4, 6}, only_summon_and_share=True, share_enable=True)
    use, cand = FakeTask(m).active_star_plan()
    assert (use, cand) == (True, {3, 4, 6})


def test_plan_uses_battle_stars_in_battler_mode():
    # only_summon_and_share 关掉 -> 看 battle 勾选，share 勾选完全不参与
    m = md(battle={4}, share={1, 2, 3}, only_summon_and_share=False)
    use, cand = FakeTask(m).active_star_plan()
    assert (use, cand) == (True, {4})


def test_plan_ignores_share_stars_when_share_disabled():
    # 分享没开启：即使 only_summon_and_share=True 也按打手侧算
    m = md(battle={2, 3}, share={5}, only_summon_and_share=True, share_enable=False)
    use, cand = FakeTask(m).active_star_plan()
    assert (use, cand) == (True, {2, 3})


def test_plan_all_stars_skips_eye_queue():
    # 6 档全勾 = 不限星级，退回直接点「寻找鬼王」（默认之眼，实测从 3 星起）
    for kwargs in (dict(share=ALL, only_summon_and_share=True, share_enable=True),
                   dict(battle=ALL, only_summon_and_share=False)):
        use, _ = FakeTask(md(**kwargs)).active_star_plan()
        assert use is False, kwargs


def test_plan_empty_selection_still_uses_queue_and_summons_nothing():
    # 全不勾：走队列但候选为空 -> summon_by_eye_queue 拒绝召唤
    use, cand = FakeTask(md(battle=set(), only_summon_and_share=False)).active_star_plan()
    assert use is True and cand == set()


# ----------------------------------------------------------- 分享侧判定

def test_share_filter_uses_exact_star_when_we_summoned_it():
    assert FakeTask(md(share={3, 4}), last_star=3).share_star_ok() is True
    assert FakeTask(md(share={3, 4}), last_star=4).share_star_ok() is True
    assert FakeTask(md(share={3, 4}), last_star=6, star56=True).share_star_ok() is False
    assert FakeTask(md(share={3, 4, 6}), last_star=6, star56=True).share_star_ok() is True
    assert FakeTask(md(share=set()), last_star=3).share_star_ok() is False


def test_share_filter_falls_back_to_coarse_check_when_star_unknown():
    assert FakeTask(md(share={5, 6}), last_star=0, star56=True).share_star_ok() is True
    assert FakeTask(md(share={5, 6}), last_star=0, star56=False).share_star_ok() is False
    assert FakeTask(md(share={3, 4}), last_star=0, star56=False).share_star_ok() is True
    assert FakeTask(md(share={3, 4}), last_star=0, star56=True).share_star_ok() is False
    assert FakeTask(md(share=ALL), last_star=0, star56=True).share_star_ok() is True


# ----------------------------------------------------------- 打手侧判定

def test_battle_filter_uses_exact_star_when_we_summoned_it():
    assert FakeTask(md(battle={4}), last_star=4).own_boss_star_ok() is True
    assert FakeTask(md(battle={4}), last_star=3).own_boss_star_ok() is False
    assert FakeTask(md(battle={5, 6}), last_star=6, star56=True).own_boss_star_ok() is True
    assert FakeTask(md(battle={6}), last_star=5).own_boss_star_ok() is False


def test_battle_filter_falls_back_to_coarse_check_when_star_unknown():
    # 上次运行留下的鬼王：只能按 5-6 vs 1-4 粗判
    assert FakeTask(md(battle={1, 2, 3, 4}), last_star=0, star56=True).own_boss_star_ok() is False
    assert FakeTask(md(battle={1, 2, 3, 4}), last_star=0, star56=False).own_boss_star_ok() is True
    assert FakeTask(md(battle={5, 6}), last_star=0, star56=True).own_boss_star_ok() is True
    assert FakeTask(md(battle=ALL), last_star=0, star56=True).own_boss_star_ok() is True
    assert FakeTask(md(battle=set()), last_star=0, star56=False).own_boss_star_ok() is False


def test_legacy_only_star_1_4_true_behaves_as_before():
    # 旧「只打1-4星」= 勾 {1,2,3,4}：5/6 星不打，1-4 星照打
    m = md(legacy_oss=True)
    assert FakeTask(m, last_star=0, star56=True).own_boss_star_ok() is False
    assert FakeTask(m, last_star=0, star56=False).own_boss_star_ok() is True
    use, cand = FakeTask(m).active_star_plan()
    assert (use, cand) == (True, {1, 2, 3, 4})


# --------------------------------------------------------- 星点识别

def make_queue_image(stars, pitch=99, first_left=466):
    """合成一张队列面板：每张卡的星点行画 len 个亮橙点 + 6-len 个灰点，并带上金边。"""
    img = np.zeros((720, 1280, 3), dtype=np.uint8)
    y0, y1 = Star56.EYE_PIP_Y
    for i, star in enumerate(stars):
        left = first_left + i * pitch
        for k in range(6):
            x0 = left + k * 9
            img[y0 + 2:y1 - 2, x0:x0 + 8] = (220, 140, 60) if k < star else (110, 110, 120)
        # 卡框金边：宽 4px 的亮条，必须被 EYE_PIP_MIN_RUN=5 排除
        img[y0 + 2:y1 - 2, left - 9:left - 5] = (220, 140, 60)
        img[y0 + 2:y1 - 2, left + 60:left + 64] = (220, 140, 60)
    return img


def test_detect_eye_cards_reads_star_from_pips():
    task = FakeTask(MetaDemon())
    got = task.detect_eye_cards(make_queue_image([3, 4, 5, 6]))
    assert [s for s, x, y in got] == [3, 4, 5, 6], got


def test_detect_eye_cards_click_point_is_card_center():
    task = FakeTask(MetaDemon())
    got = task.detect_eye_cards(make_queue_image([2, 5]))
    assert [s for s, x, y in got] == [2, 5]
    # 点行起点 466 -> 卡片中心 466 + 9*3 = 493（与实机图标匹配算出的 495 差 2px）
    assert [x for s, x, y in got] == [493, 592]


def test_detect_eye_cards_sorts_ascending():
    task = FakeTask(MetaDemon())
    got = task.detect_eye_cards(make_queue_image([6, 2, 4]))
    assert [s for s, x, y in got] == [2, 4, 6]


def test_detect_eye_cards_is_empty_on_other_pages():
    task = FakeTask(MetaDemon())
    assert task.detect_eye_cards(np.zeros((720, 1280, 3), dtype=np.uint8)) == []


if __name__ == '__main__':
    fns = [(n, f) for n, f in sorted(globals().items()) if n.startswith('test_') and callable(f)]
    failed = 0
    for name, fn in fns:
        try:
            fn()
            print(f'  PASS  {name}')
        except AssertionError as e:
            failed += 1
            print(f'  FAIL  {name}: {e}')
    print(f'\n{len(fns) - failed}/{len(fns)} passed')
    sys.exit(1 if failed else 0)
