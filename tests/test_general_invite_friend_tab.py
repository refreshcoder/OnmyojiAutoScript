# This Python file uses the following encoding: utf-8
"""
YYS-general-invite-friend-tab 回归用例。

2026-12-01 12:02，八岐大蛇（御魂拾层，队长）卡在「邀请队友」的好友列表里：

    while index == 0 用 I_FLAG_1_ON.match_mean_color(image, (227, 193, 153), 10)
    判断「好友」页签是否选中。但 RuleImage.__init__ 会把所有 roi_back 统一外扩
    ROI_BACK_EXPAND=2 像素（module/atom/image.py:17）：

        (354,126,62,21) -> 实际采样区 (352,124,66,25)
        实测均值 (212.5, 179.4, 142.7)   目标 (227, 193, 153)
        通道差     14.5,   13.6,   10.3   B 通道刚好越过 bias=10

    -> 判定永远 False -> 每 1.2s 点一次 GI_FLAG_1_OFF -> 8 次后
       GameTooManyClickError: Too many click for a button: GI_FLAG_1_OFF
    -> game stuck, will be restarted -> Orochi 连败 3 次
    -> Request human takeover -> Script LEVEL process exit 1

    而截图里「好友」页签明明是选中态（奶油色胶囊），列表里 MAVEL / 小登不懂爱 都在。

顺手发现的第二处（同一张界面，2026-11-25 11:01 的截图里「最近」选中）：
    I_FLAG_2_ON 的 roi 被 76e2a874(#1509) 改到了页签栏上方的空白区
    (472,82,32,11)/(454,74,56,26)，选中态均值 (198,155,124) 判不出来；旧模板又是 32x11
    纯奶油块（std≈1），模板匹配同样不可用。
    这里把 roi 还原成 439be142(#1443) 的页签内区域 (471,128,54,18)，并按同一区域重截模板。
    https://github.com/runhey/OnmyojiAutoScript/issues/1844

修法：
    1. 页签判定统一改成「未外扩的原始 ROI」采样均值色：
       RuleImage.match_mean_color_unexpanded()；
    2. 「好友」页签因为模板带结构（std≈30），改回模板匹配 appear，
       实测选中 0.933 / 未选中 I_FLAG_1_OFF 0.431，区分度更足；
    3. 点 I_FLAG_x_OFF 前先确认它真的在（appear_then_click），不再连点；
    4. 别顺手把上游 fe65e54b 的 56x15 纯奶油色 gi_flag_1_on.png 拿过来：
       那块模板 std≈1，匹配实测只有 0.365 < 0.8，页签判定会再次死循环。

跑法（宿主没有 cv2，用容器）：
    docker exec oas bash -lc 'cd /app/OnmyojiAutoScript && python3 tests/test_general_invite_friend_tab.py'
"""
import sys
from pathlib import Path

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from module.atom.image import ROI_BACK_EXPAND  # noqa: E402
from module.base.utils import expand_roi  # noqa: E402
from tasks.Component.GeneralInvite.assets import GeneralInviteAssets as A  # noqa: E402

FAILS = []

# 事故现场 1：「好友」页签选中，列表里有 MAVEL / 小登不懂爱，判定却说没选中。
FRIEND_SELECTED_SHOT = 'log/error/1796097735870/2026-12-01_12-02-15-857903.png'
# 事故现场 2：「最近」页签选中（同一界面），用来说明 I_FLAG_2_ON 不能走模板匹配。
RECENT_SELECTED_SHOT = 'log/error/1795575700453/2026-11-25_11-01-40-413931.png'

# 页签选中态的奶油色，general_invite.py / solo.py 里都以 bias=10 比较它。
INVITE_FLAG_ON = (227, 193, 153)
BIAS = 10


def check(name, cond):
    if cond:
        print(f'  ok   {name}')
    else:
        FAILS.append(name)
        print(f'  FAIL {name}')


def read_image(path):
    image = cv2.imread(str(ROOT / path))
    if image is None:
        return None
    return cv2.cvtColor(image, cv2.COLOR_BGR2RGB)


def mean_of(image, roi):
    x, y, w, h = [int(v) for v in roi]
    return cv2.mean(image[y:y + h, x:x + w])[:3]


def in_window(mean, color=INVITE_FLAG_ON, bias=BIAS):
    return all(abs(mean[i] - color[i]) <= bias for i in range(3))


FLAGS = {
    1: A.I_FLAG_1_ON,
    2: A.I_FLAG_2_ON,
    3: A.I_FLAG_3_ON,
    4: A.I_FLAG_4_ON,
}
FLAGS_OFF = {
    1: A.I_FLAG_1_OFF,
    2: A.I_FLAG_2_OFF,
    3: A.I_FLAG_3_OFF,
    4: A.I_FLAG_4_OFF,
}


def selected_tab(image):
    """用 OFF 模板（唯一可靠的信号）反推这张帧选中的是哪个页签。

    OFF 模板在「未选中」上稳定 0.97+，在「选中」上只有 0.43~0.48。
    """
    scores = {i: FLAGS_OFF[i].match(image) or FLAGS_OFF[i].last_score for i in FLAGS_OFF}
    return min(scores, key=lambda i: scores[i]), {i: round(scores[i], 3) for i in scores}


def test_asset_geometry():
    rule = A.I_FLAG_1_ON
    template = read_image(rule.file.replace('./', ''))
    check('I_FLAG_1_ON 模板文件存在', template is not None)
    if template is None:
        return
    height, width = template.shape[:2]
    check(f'模板尺寸 {width}x{height} 与 roi_front {tuple(rule.roi_front[2:])} 一致',
          (width, height) == (rule.roi_front[2], rule.roi_front[3]))

    baseline = expand_roi(rule.roi_front, ROI_BACK_EXPAND)
    check(f'roi_back 仍是 roi_front 外扩 {ROI_BACK_EXPAND}px 的结果（{tuple(rule.roi_back)}）',
          tuple(int(v) for v in rule.roi_back) == tuple(int(v) for v in baseline))

    std = [float(v) for v in template.reshape(-1, 3).std(axis=0)]
    check(f'I_FLAG_1_ON 模板带结构（std {std[0]:.1f}/{std[1]:.1f}/{std[2]:.1f}），才敢用模板匹配',
          min(std) > 10)

    recent = A.I_FLAG_2_ON
    recent_template = read_image(recent.file.replace('./', ''))
    check('I_FLAG_2_ON 模板文件存在', recent_template is not None)
    if recent_template is None:
        return
    height, width = recent_template.shape[:2]
    check(f'「最近」模板尺寸 {width}x{height} 与 roi_front {tuple(recent.roi_front[2:])} 一致',
          (width, height) == (recent.roi_front[2], recent.roi_front[3]))
    in_screen = recent.roi_front[0] >= 0 and recent.roi_front[1] >= 0 \
        and recent.roi_front[0] + recent.roi_front[2] <= 1280 and recent.roi_front[1] + recent.roi_front[3] <= 720
    check(f'「最近」roi {tuple(recent.roi_front)} 在 1280x720 画面内', in_screen)


def test_friend_tab_template_match():
    """「好友」页签：模板匹配认得出选中态，也不会把选中态误判成未选中。"""
    image = read_image(FRIEND_SELECTED_SHOT)
    if image is None:
        print('  skip 事故截图已被日志清理')
        return
    on = A.I_FLAG_1_ON
    check(f'选中态命中（{on.match(image) or on.last_score:.3f} >= {on.threshold}）', on.last_score >= on.threshold)
    off = A.I_FLAG_1_OFF
    off.match(image)
    check(f'选中态下 I_FLAG_1_OFF 不命中（{off.last_score:.3f} < {off.threshold}），不会白点',
          off.last_score < off.threshold)


def test_recent_tab_detection():
    """「最近」页签：#1509 把 roi 移到页签栏上方后曾经永远认不出来。"""
    image = read_image(RECENT_SELECTED_SHOT)
    if image is None:
        print('  skip 事故截图已被日志清理')
        return
    on = A.I_FLAG_2_ON
    check('未外扩的原始 ROI 能认出选中的「最近」',
          on.match_mean_color_unexpanded(image, INVITE_FLAG_ON, BIAS))
    mean = mean_of(image, on.roi_front)
    print(f'  info 「最近」选中态均值 {[round(v, 1) for v in mean]}')
    check(f'「最近」选中态均值 ({INVITE_FLAG_ON}) 差 {(BIAS)} 以内', in_window(mean))

    on.match(image)
    print(f'  info 「最近」模板匹配自匹配 {on.last_score:.3f}（阈值 {on.threshold}，未选中帧只差 0.014，所以走均值色）')

    friend_image = read_image(FRIEND_SELECTED_SHOT)
    if friend_image is not None:
        check('「好友」选中时不会被误判成选中的「最近」',
              not on.match_mean_color_unexpanded(friend_image, INVITE_FLAG_ON, BIAS))


def test_expanded_roi_kills_the_old_mean_color_check():
    """文档化旧实现为什么必死：外扩 2px 把页签棕边算进均值，B 通道差 10.3 > 10。"""
    image = read_image(FRIEND_SELECTED_SHOT)
    if image is None:
        print('  skip 事故截图已被日志清理')
        return
    expanded = mean_of(image, A.I_FLAG_1_ON.roi_back)
    unexpanded = mean_of(image, expand_roi(A.I_FLAG_1_ON.roi_back, -ROI_BACK_EXPAND))
    print(f'  info 外扩后均值 {[round(v, 1) for v in expanded]} / 原始均值 {[round(v, 1) for v in unexpanded]}')
    check('外扩后的采样区均值跑出 bias 窗口（旧实现在这里死循环）', not in_window(expanded))
    check('还原成原始 ROI 后均值落回 bias 窗口（match_mean_color_unexpanded）', in_window(unexpanded))
    check('match_mean_color_unexpanded 与手算原始 ROI 均值一致',
          A.I_FLAG_1_ON.match_mean_color_unexpanded(image, INVITE_FLAG_ON, BIAS) == in_window(unexpanded))


def test_all_invite_frames():
    """把日志里所有邀请界面帧按选中页签分类，逐个验证检测函数。"""
    checked = {1: 0, 2: 0}
    bad = []
    for path in sorted((ROOT / 'log/error').glob('*/*.png')):
        image = read_image(path)
        if image is None or not A.I_INVITE_ENSURE.match(image):
            continue
        tab, scores = selected_tab(image)
        if tab not in checked:
            continue
        checked[tab] += 1
        if tab == 1:
            ok = A.I_FLAG_1_ON.match(image) and A.I_FLAG_1_ON.last_score >= A.I_FLAG_1_ON.threshold
        else:
            ok = A.I_FLAG_2_ON.match_mean_color_unexpanded(image, INVITE_FLAG_ON, BIAS)
        if not ok:
            bad.append((path.parent.name, tab, scores))
    check(f'邀请界面帧覆盖到「好友」{checked[1]} 张 /「最近」{checked[2]} 张', checked[1] > 0 and checked[2] > 0)
    check(f'全部认出选中的页签（失败 {bad[:3]}）', not bad)


def test_general_invite_tab_loops():
    src = (ROOT / 'tasks/Component/GeneralInvite/general_invite.py').read_text(encoding='utf-8')
    friend = src.split('while index == 0:')[1].split('while index == 1:')[0]
    recent = src.split('while index == 1:')[1].split('while index == 2:')[0]
    check('「好友」页签不再用 match_mean_color 判选中', 'match_mean_color(self.device.image' not in friend)
    check('「好友」页签用模板匹配 appear(I_FLAG_1_ON)', 'self.appear(self.I_FLAG_1_ON)' in friend)
    check('点 I_FLAG_1_OFF 前先确认它真的在', 'appear_then_click(self.I_FLAG_1_OFF' in friend)
    check('「最近」页签比未外扩的均值色', 'match_mean_color_unexpanded(self.device.image, self.INVITE_FLAG_ON' in recent)
    check('「最近」页签不走模板匹配', 'appear(self.I_FLAG_2_ON)' not in recent)


def test_solo_tab_loops():
    src = (ROOT / 'tasks/Exploration/solo.py').read_text(encoding='utf-8')
    check('四个页签统一走 _tab_selected',
          sum(1 for i in (1, 2, 3, 4) if f'if self._tab_selected(' in src and src.count('self._tab_selected(') >= 4) >= 1)
    check('_tab_selected 用未外扩 ROI 的均值色', 'match_mean_color_unexpanded(self.device.image, self.INVITE_FLAG_ON' in src)
    body = src.split('while index == 0:')[1].split('while index == 1:')[0]
    check('页签切换不再直接拿外扩后的 roi_back 采样', 'match_mean_color(self.device.image, self.INVITE_FLAG_ON, 10)' not in body)
    check('点 I_FLAG_1_OFF 前先确认它真的在', 'appear_then_click(self.I_FLAG_1_OFF' in body)


def test_asset_recent_roi_not_above_tab_bar():
    """#1509 的回归：I_FLAG_2_ON 的 roi 不能跑到页签栏上方的空白区。"""
    image = read_image(RECENT_SELECTED_SHOT)
    if image is None:
        print('  skip 事故截图已被日志清理')
        return
    x, y, w, h = A.I_FLAG_2_ON.roi_front
    band = image[70:160, max(0, x - 25):x + w + 25]
    gray = cv2.cvtColor(band, cv2.COLOR_RGB2GRAY)
    ys = np.where(gray.max(axis=1) > 180)[0]
    check('页签栏有亮像素可测', ys.size > 0)
    if ys.size == 0:
        return
    top, bottom = 70 + int(ys.min()), 70 + int(ys.max())
    print(f'  info 页签栏亮区 y {top}..{bottom}，roi y {y}..{y + h}')
    check('「最近」roi 落在页签亮区里（不在上方空白区）', y >= top and y + h <= bottom + 2)


if __name__ == '__main__':
    for case in [v for k, v in sorted(globals().items()) if k.startswith('test_')]:
        print(case.__name__)
        case()
    print('\n%d failed' % len(FAILS))
    sys.exit(1 if FAILS else 0)
