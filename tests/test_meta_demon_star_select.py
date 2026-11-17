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
    BOSS_PIP_Y = Star56.BOSS_PIP_Y
    BOSS_PIP_X0 = Star56.BOSS_PIP_X0
    BOSS_PIP_PITCH = Star56.BOSS_PIP_PITCH
    BOSS_PIP_WIDTH = Star56.BOSS_PIP_WIDTH
    BOSS_PIP_LIT_MIN = Star56.BOSS_PIP_LIT_MIN
    BOSS_PIP_DARK_MAX = Star56.BOSS_PIP_DARK_MAX
    BOSS_PIP_GAP_MIN = Star56.BOSS_PIP_GAP_MIN
    active_star_plan = ScriptTask.active_star_plan
    share_star_ok = ScriptTask.share_star_ok
    own_boss_star_ok = ScriptTask.own_boss_star_ok
    read_own_boss_star = Star56.read_own_boss_star
    detect_eye_cards = Star56.detect_eye_cards

    def __init__(self, meta, last_star=0, star56=False, card_star=None):
        self.config = types.SimpleNamespace(meta_demon=meta)
        self.device = types.SimpleNamespace(image=None)
        self._last_summon_star = last_star
        self._star56 = star56
        self._card_star = card_star

    def is_star56(self):
        return self._star56

    def read_own_boss_star(self, image):
        # card_star 显式注入时用它（模拟读出某星级 / 读不出来），否则跑真实现处合成图
        if self._card_star is not None:
            return self._card_star
        return Star56.read_own_boss_star(self, image)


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
    assert FakeTask(md(share={5, 6}), last_star=0, star56=True, card_star=0).share_star_ok() is True
    assert FakeTask(md(share={5, 6}), last_star=0, star56=False, card_star=0).share_star_ok() is False
    assert FakeTask(md(share={3, 4}), last_star=0, star56=False, card_star=0).share_star_ok() is True
    assert FakeTask(md(share={3, 4}), last_star=0, star56=True, card_star=0).share_star_ok() is False
    assert FakeTask(md(share=ALL), last_star=0, star56=True, card_star=0).share_star_ok() is True


# ----------------------------------------------------------- 打手侧判定

def test_battle_filter_uses_exact_star_when_we_summoned_it():
    assert FakeTask(md(battle={4}), last_star=4).own_boss_star_ok() is True
    assert FakeTask(md(battle={4}), last_star=3).own_boss_star_ok() is False
    assert FakeTask(md(battle={5, 6}), last_star=6, star56=True).own_boss_star_ok() is True
    assert FakeTask(md(battle={6}), last_star=5).own_boss_star_ok() is False


def test_battle_filter_falls_back_to_coarse_check_when_star_unknown():
    # 上次运行留下的鬼王，且卡片星点读不出来（card_star=0）：只能按 5-6 vs 1-4 粗判
    assert FakeTask(md(battle={1, 2, 3, 4}), last_star=0, star56=True, card_star=0).own_boss_star_ok() is False
    assert FakeTask(md(battle={1, 2, 3, 4}), last_star=0, star56=False, card_star=0).own_boss_star_ok() is True
    assert FakeTask(md(battle={5, 6}), last_star=0, star56=True, card_star=0).own_boss_star_ok() is True
    assert FakeTask(md(battle=ALL), last_star=0, star56=True, card_star=0).own_boss_star_ok() is True
    assert FakeTask(md(battle=set()), last_star=0, star56=False, card_star=0).own_boss_star_ok() is False


def test_legacy_only_star_1_4_true_behaves_as_before():
    # 旧「只打1-4星」= 勾 {1,2,3,4}：5/6 星不打，1-4 星照打
    m = md(legacy_oss=True)
    assert FakeTask(m, last_star=0, star56=True, card_star=0).own_boss_star_ok() is False
    assert FakeTask(m, last_star=0, star56=False, card_star=0).own_boss_star_ok() is True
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


def make_boss_card_image(star, dim=False):
    """合成「自己发现」槽位：6 个星点，前 star 个亮。dim=True 模拟未点亮更暗。"""
    img = np.zeros((720, 1280, 3), dtype=np.uint8)
    y0, y1 = Star56.BOSS_PIP_Y
    for i in range(6):
        x0 = Star56.BOSS_PIP_X0 + i * Star56.BOSS_PIP_PITCH
        color = (220, 150, 70) if i < star else (110, 110, 120)
        img[y0 + 2:y1 - 2, x0:x0 + Star56.BOSS_PIP_WIDTH] = color
    return img


def test_read_own_boss_star_counts_lit_pips():
    task = FakeTask(MetaDemon())
    for star in (1, 2, 3, 4, 5, 6):
        assert task.read_own_boss_star(make_boss_card_image(star)) == star, star


def test_read_own_boss_star_empty_slot_returns_zero():
    task = FakeTask(MetaDemon())
    assert task.read_own_boss_star(np.zeros((720, 1280, 3), dtype=np.uint8)) == 0


def test_read_own_boss_star_refuses_ambiguous_pips():
    """双峰自检：点亮簇与未点亮簇分不开时返回 0，让调用方退回粗判。"""
    task = FakeTask(MetaDemon())
    img = make_boss_card_image(3)
    y0, y1 = Star56.BOSS_PIP_Y
    # 第 4 个槽只画满高度 1 列亮核 -> 占比 18/162≈0.11，落在 DARK_MAX(0.10) 之上、LIT_MIN(0.15) 之下
    x0 = Star56.BOSS_PIP_X0 + 3 * Star56.BOSS_PIP_PITCH
    img[y0:y1, x0:x0 + 1] = (220, 150, 70)
    assert task.read_own_boss_star(img) == 0
    # 反过来：把那个槽彻底点亮，就该读出 4 星
    img[y0 + 2:y1 - 2, x0:x0 + Star56.BOSS_PIP_WIDTH] = (220, 150, 70)
    assert task.read_own_boss_star(img) == 4


def test_leftover_boss_uses_card_pips_instead_of_coarse_check():
    # 上次运行留下的 3 星鬼王：旧逻辑只能判“非 5/6”；现在能拿到精确星级 3
    m = md(battle={3})
    t = FakeTask(m, last_star=0, star56=False, card_star=3)
    assert t.own_boss_star_ok() is True
    # 同样这只，如果勾的是 {4}，精确星级会拒掉（粗判则会误放行）
    assert FakeTask(md(battle={4}), last_star=0, star56=False, card_star=3).own_boss_star_ok() is False
    # 而卡片读不出来（card_star=0）时退回粗判，行为与改动前一致
    assert FakeTask(md(battle={4}), last_star=0, star56=False, card_star=0).own_boss_star_ok() is True

def test_share_filter_uses_card_pips_for_leftover_boss():
    assert FakeTask(md(share={3, 4}), last_star=0, card_star=4).share_star_ok() is True
    assert FakeTask(md(share={3, 4}), last_star=0, card_star=6, star56=True).share_star_ok() is False
    # 读不出来 -> 退回 is_star56 粗判
    assert FakeTask(md(share={5, 6}), last_star=0, card_star=0, star56=True).share_star_ok() is True


# ------------------------------------------------------- 2.5倍伤害校正

class _FakeRule:
    """假 RuleImage：按脚本回答匹配结果，并把 roi_front 停在约定位置。"""
    def __init__(self, results, front):
        self.results = list(results)
        self.front = list(front)

    def match(self, image):
        if not self.results:
            return False
        return self.results.pop(0)


class FakeBoostTask:
    """只跑 ensure_damage_boost 需要的接口，不碰设备。"""
    DAMAGE_BOOST_CIRCLE_OFFSET = ScriptTask.DAMAGE_BOOST_CIRCLE_OFFSET
    damage_boost_state = ScriptTask.damage_boost_state
    ensure_damage_boost = ScriptTask.ensure_damage_boost

    def __init__(self, text_results, off_results, front=(1170, 510, 95, 32)):
        self.I_MD_DAMAGE_TEXT = _FakeRule(text_results, front)
        self.I_MD_DAMAGE_OFF = _FakeRule(off_results, (1126, 506, 42, 38))
        self.device = types.SimpleNamespace(image=None, clicks=[], click_record_remove=lambda _n: None)
        self.device.click = lambda x, y: self.device.clicks.append((x, y))

    def screenshot(self):
        pass

    def appear(self, rule):
        ok = rule.match(None)
        if ok:
            rule.roi_front = rule.front
        return ok


def test_damage_boost_clicks_when_state_wrong():
    # 要求开启，当前 OFF（行找到 + OFF 圆找到）-> 点一次 -> 变 ON -> 成功
    t = FakeBoostTask(text_results=[True, True], off_results=[True, False])
    assert t.ensure_damage_boost(True) is True
    # 点击点 = 文字左边界 - 22，垂直居中（实机量出）
    assert t.device.clicks == [(1170 - 22, 510 + 16)], t.device.clicks


def test_damage_boost_does_nothing_when_already_right():
    # 要求关闭，当前 OFF -> 不该点
    t = FakeBoostTask(text_results=[True], off_results=[True])
    assert t.ensure_damage_boost(False) is True
    assert t.device.clicks == []
    # 要求开启，当前 ON（行在、OFF 圆找不到）-> 也不该点
    t = FakeBoostTask(text_results=[True], off_results=[False])
    assert t.ensure_damage_boost(True) is True
    assert t.device.clicks == []


def test_damage_boost_skips_when_row_absent():
    # 不在鬼王详情页：那一行找不到 -> 不盲点，直接返回 False
    t = FakeBoostTask(text_results=[False], off_results=[])
    assert t.ensure_damage_boost(True) is False
    assert t.device.clicks == []


def test_damage_boost_gives_up_after_three_clicks():
    # 怎么点都不变（如点击未生效）：最多 3 次就收手，不无限循环
    t = FakeBoostTask(text_results=[True] * 5, off_results=[True] * 5)
    assert t.ensure_damage_boost(True) is False
    assert len(t.device.clicks) == 3


def test_damage_boost_click_tracks_shifted_row():
    # 右侧面板因阵容名宽度左移（实机 1170 -> 1155），点击点要跟着变
    t = FakeBoostTask(text_results=[True, True], off_results=[True, False], front=(1155, 510, 95, 32))
    assert t.ensure_damage_boost(True) is True
    assert t.device.clicks == [(1133, 526)], t.device.clicks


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
