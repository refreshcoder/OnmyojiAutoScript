"""超鬼王「逐星多选」(share_star_1..6) 的回归用例。

覆盖三件事：
1. 旧的下拉单选 share_star(all/1-4/3-4/5-6) -> 6 个复选框的迁移；
2. 召唤侧 eye_queue_plan：要不要走之眼队列、队列里允许挑哪些星级；
3. 分享侧 share_star_ok：这只鬼王该不该分享；
4. detect_eye_cards：只靠星点行数亮橙 pip 能否数出星级（合成图，不依赖实机素材）。

不依赖设备/游戏，直接 `python3 tests/test_meta_demon_star_select.py` 也能跑。
"""
import sys
import types
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import numpy as np

from tasks.MetaDemon.config import MetaDemon
from tasks.MetaDemon.script_task import ScriptTask, Star56


def meta(legacy=None, stars=None, only_star_1_4=False, only_summon_and_share=False, share_enable=True):
    md_share = {'enable': share_enable}
    if legacy:
        md_share['share_star'] = legacy
    if stars is not None:
        md_share.update({f'share_star_{n}': (n in stars) for n in range(1, 7)})
    return MetaDemon(md_share=md_share,
                     meta_demon_config={'only_star_1_4': only_star_1_4,
                                        'only_summon_and_share': only_summon_and_share})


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
    eye_queue_plan = ScriptTask.eye_queue_plan
    share_star_ok = ScriptTask.share_star_ok
    detect_eye_cards = Star56.detect_eye_cards

    def __init__(self, md, last_star=0, star56=False):
        self.config = types.SimpleNamespace(meta_demon=md)
        self._last_summon_star = last_star
        self._star56 = star56

    def is_star56(self):
        return self._star56


# ---------------------------------------------------------------- migration

def test_legacy_single_select_migrates_to_checkboxes():
    assert meta(legacy='all').md_share.stars == {1, 2, 3, 4, 5, 6}
    assert meta(legacy='1-4').md_share.stars == {1, 2, 3, 4}
    assert meta(legacy='3-4').md_share.stars == {3, 4}
    assert meta(legacy='5-6').md_share.stars == {5, 6}
    # 非法值退回旧默认 5-6
    assert meta(legacy='bogus').md_share.stars == {5, 6}


def test_migration_overrides_defaults_for_unselected_stars():
    # 5/6 的字段默认是 True，迁移到 {3,4} 时必须把它们显式置 False
    md = meta(legacy='3-4')
    assert md.md_share.share_star_5 is False
    assert md.md_share.share_star_6 is False
    assert md.md_share.share_star_3 is True


def test_default_is_same_as_old_default():
    assert MetaDemon().md_share.stars == {5, 6}


def test_serialized_config_has_no_legacy_key():
    assert 'share_star' not in MetaDemon().model_dump()['md_share']


# ---------------------------------------------------------------- summon side

def test_summon_plan_matches_old_behaviour_for_current_configs():
    # LEVEL: 分享模式 + 旧值 3-4  ->  走队列，候选 {3,4}
    use, cand = FakeTask(meta(legacy='3-4', only_summon_and_share=True)).eye_queue_plan()
    assert (use, cand) == (True, {3, 4})
    # MAVEL: 打手模式 + 只打 1-4 星 -> 走队列，候选 1-4
    use, cand = FakeTask(meta(legacy='5-6', only_star_1_4=True, share_enable=False)).eye_queue_plan()
    assert (use, cand) == (True, {1, 2, 3, 4})


def test_all_stars_selected_skips_eye_queue():
    # 6 档全勾 = 不限星级，退回直接点「寻找鬼王」
    use, _ = FakeTask(meta(stars={1, 2, 3, 4, 5, 6}, only_summon_and_share=True)).eye_queue_plan()
    assert use is False


def test_arbitrary_combination_keeps_queue():
    for stars in ({3, 4, 6}, {2, 6}, {4}, {5}, {1, 6}):
        use, cand = FakeTask(meta(stars=stars, only_summon_and_share=True)).eye_queue_plan()
        assert (use, cand) == (True, stars), stars


def test_nothing_selected_yields_empty_candidates():
    # 全不勾：走队列但候选为空 -> summon_by_eye_queue 会拒绝召唤
    use, cand = FakeTask(meta(stars=set(), only_summon_and_share=True)).eye_queue_plan()
    assert use is True and cand == set()


# ----------------------------------------------------------------- share side

def test_share_filter_uses_exact_star_when_we_summoned_it():
    assert FakeTask(meta(stars={3, 4}), last_star=3).share_star_ok() is True
    assert FakeTask(meta(stars={3, 4}), last_star=4).share_star_ok() is True
    assert FakeTask(meta(stars={3, 4}), last_star=6, star56=True).share_star_ok() is False
    assert FakeTask(meta(stars={3, 4, 6}), last_star=6, star56=True).share_star_ok() is True
    assert FakeTask(meta(stars=set()), last_star=3).share_star_ok() is False


def test_share_filter_falls_back_to_coarse_check_when_star_unknown():
    # 星级未知（槽位里本来就有鬼王）：只能按 5-6 vs 1-4 粗判
    assert FakeTask(meta(stars={5, 6}), last_star=0, star56=True).share_star_ok() is True
    assert FakeTask(meta(stars={5, 6}), last_star=0, star56=False).share_star_ok() is False
    assert FakeTask(meta(stars={3, 4}), last_star=0, star56=False).share_star_ok() is True
    assert FakeTask(meta(stars={3, 4}), last_star=0, star56=True).share_star_ok() is False


def test_all_stars_selected_always_shares():
    assert FakeTask(meta(stars={1, 2, 3, 4, 5, 6}), last_star=0, star56=True).share_star_ok() is True


# ------------------------------------------------------------- card detection

def make_queue_image(stars, y=Star56.EYE_PIP_Y[0], pitch=99, first_left=466):
    """合成一张队列面板：每张卡的星点行画 len 个亮橙点 + 6-len 个灰点，并带上金边。"""
    img = np.zeros((720, 1280, 3), dtype=np.uint8)
    y0, y1 = Star56.EYE_PIP_Y
    for i, star in enumerate(stars):
        left = first_left + i * pitch          # 点行起点
        for k in range(6):
            x0 = left + k * 9
            color = (220, 140, 60) if k < star else (110, 110, 120)  # 亮橙 / 未点亮灰
            img[y0 + 2:y1 - 2, x0:x0 + 8] = color
        # 卡框金边：宽 4px 的亮条，必须被 EYE_PIP_MIN_RUN=5 排除
        img[y0 + 2:y1 - 2, left - 9:left - 5] = (220, 140, 60)
        img[y0 + 2:y1 - 2, left + 60:left + 64] = (220, 140, 60)
    return img


def test_detect_eye_cards_reads_star_from_pips():
    task = FakeTask(MetaDemon())
    img = make_queue_image([3, 4, 5, 6])
    got = task.detect_eye_cards(img)
    assert [s for s, x, y in got] == [3, 4, 5, 6], got


def test_detect_eye_cards_click_point_is_card_center():
    task = FakeTask(MetaDemon())
    got = task.detect_eye_cards(make_queue_image([2, 5]))
    assert [s for s, x, y in got] == [2, 5]
    # 点行起点 466 -> 卡片中心 466 + 9*3 = 493（与实机图标匹配算出的 495 差 2px）
    assert [x for s, x, y in got] == [493, 592]


def test_detect_eye_cards_is_empty_on_other_pages():
    task = FakeTask(MetaDemon())
    assert task.detect_eye_cards(np.zeros((720, 1280, 3), dtype=np.uint8)) == []


def test_detect_eye_cards_sorts_ascending():
    task = FakeTask(MetaDemon())
    got = task.detect_eye_cards(make_queue_image([6, 2, 4]))
    assert [s for s, x, y in got] == [2, 4, 6]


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
