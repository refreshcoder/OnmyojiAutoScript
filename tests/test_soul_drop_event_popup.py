# This Python file uses the following encoding: utf-8
"""
YYS-soul-drop-event-patch 回归用例。

2026-11-28 00:00 起「时运加成」活动（11-28 00:00 ~ 11-29 23:59）在八岐大蛇战斗
结算后弹全屏选御魂弹窗（标题「时运加成 / 御魂掉落种类可选」），只有右上角 X 能关。
弹窗盖住奖励页，但底部「点击屏幕继续」还露在外面，于是：

    I_REWARD 一直命中 -> C_REWARD 在 (606,603,325,87)/(25,134,224,472)/(1092,156,168,437)
    三个 ROI 里随机点，全部落在弹窗上、且都躲开 X（X 在 y=128..164，reward_3 从 y=156）
    -> 9 次点击无效 -> GameTooManyClickError: C_REWARD

实测 14:48:43 / 14:50:58 / 14:54:00 两台号同时（相差 10ms，同一场组队战斗）卡死：
号B 3 次失败后 Request human takeover + exit 255，号A 这边接着邀请 号B 超时
（Wait timeout -> Invite failed）。

修法：新增 I_EVENT_SOUL_CLOSE（右上角 X，38x36，取自 11-28 14:54 实机帧），
在 battle_wait / battle_wait_v2 的奖励循环里先点掉弹窗，再点奖励。
跑法：python tests/test_soul_drop_event_popup.py
"""
import sys
from pathlib import Path

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tasks.Component.GeneralBattle.assets import GeneralBattleAssets as A  # noqa: E402

FAILS = []

# 事故现场（11-28 14:48 / 14:50 / 14:54，两台各 3 张）。日志会被清理，缺了就跳过。
POSITIVE_SHOTS = [
    'log/error/1795848523310/2026-11-28_14-48-43-298739.png',
    'log/error/1795848523586/2026-11-28_14-48-43-578045.png',
    'log/error/1795848658682/2026-11-28_14-50-58-672353.png',
    'log/error/1795848658780/2026-11-28_14-50-58-773720.png',
    'log/error/1795848840777/2026-11-28_14-54-00-766197.png',
    'log/error/1795848840783/2026-11-28_14-54-00-776639.png',
]

# 好友页右上角那个 X 形似（0.9335）。它不在奖励页上，就算命中也是「点掉关闭」，
# 无害；这里只把它当已知负样本，防止以后有人拿它当「模板必须更严」的理由。
# 1795954857727 是好友聊天窗口（2026-11-29），同一个 X，形似分也是 0.9335。
NEGATIVE_ALLOWLIST = {'1794890906477', '1795954857727'}


def check(name, cond):
    if cond:
        print(f'  ok   {name}')
    else:
        FAILS.append(name)
        print(f'  FAIL {name}')


def template(rule):
    return cv2.imread(str(ROOT / rule.file.replace('./', '')))


def score(rule, image):
    x, y, w, h = rule.roi_back
    tpl = template(rule)
    if image[y:y + h, x:x + w].shape[0] < tpl.shape[0] or image[y:y + h, x:x + w].shape[1] < tpl.shape[1]:
        return 0.0
    return float(cv2.matchTemplate(image[y:y + h, x:x + w], tpl, cv2.TM_CCOEFF_NORMED).max())


def test_assets_defined_and_geometry_valid():
    rule = getattr(A, 'I_EVENT_SOUL_CLOSE', None)
    check('I_EVENT_SOUL_CLOSE 已定义', rule is not None)
    if rule is None:
        return
    tpl = template(rule)
    check('模板文件存在', tpl is not None)
    check('模板尺寸与 roi_front 一致（不一致永远匹配不上）',
          tpl is not None and (tpl.shape[0], tpl.shape[1]) == (rule.roi_front[3], rule.roi_front[2]))
    x, y, w, h = rule.roi_front
    bx, by, bw, bh = rule.roi_back
    check('roi_back 包住 roi_front',
          bx <= x and by <= y and bx + bw >= x + w and by + bh >= y + h)
    check('roi_front 在 1280x720 画面内', x >= 0 and y >= 0 and x + w <= 1280 and y + h <= 720)


def test_synthetic_positive_matches():
    rule = A.I_EVENT_SOUL_CLOSE
    tpl = template(rule)
    x, y, w, h = rule.roi_front
    image = np.zeros((720, 1280, 3), np.uint8)
    image[y:y + h, x:x + w] = tpl
    s = score(rule, image)
    check(f'模板贴回原位命中（{s:.3f} >= {rule.threshold}）', s >= rule.threshold)


def test_real_positive_screenshots():
    rule = A.I_EVENT_SOUL_CLOSE
    shots = [ROOT / p for p in POSITIVE_SHOTS if (ROOT / p).exists()]
    if not shots:
        print('  skip 事故截图已被日志清理')
        return
    for p in shots:
        image = cv2.imread(str(p))
        if image is None:
            continue
        s = score(rule, image)
        check(f'事故截图命中 {p.parent.name}（{s:.3f} >= {rule.threshold}）', s >= rule.threshold)


def test_negative_screenshots():
    """其它历史错误截图不能命中，否则会在别处乱点 X。

    日志里混着弹窗本体的事故截图（同一张图打分就是 1.0000），不能当负样本，
    按「和模板几乎逐像素相同」区分；剩下任何一张 >= 阈值都算误点风险。
    """
    rule = A.I_EVENT_SOUL_CLOSE
    dirs = sorted({p.parent for p in (ROOT / 'log/error').glob('*/*.png')})
    if not dirs:
        print('  skip 没有历史错误截图')
        return
    negatives = positives = 0
    worst = (0.0, None)
    for d in dirs:
        if d.name in NEGATIVE_ALLOWLIST:
            continue
        for p in d.glob('*.png'):
            image = cv2.imread(str(p))
            if image is None:
                continue
            s = score(rule, image)
            if s >= 0.99:
                positives += 1
                continue
            negatives += 1
            if s > worst[0]:
                worst = (s, p)
    print(f'  info 负样本 {negatives} 张，弹窗截图 {positives} 张')
    check('至少看过一批负样本', negatives >= 50)
    check(f'负样本最高分 {worst[0]:.3f} < {rule.threshold}（{worst[1].parent.name if worst[1] else "-"}）',
          worst[0] < rule.threshold)


def test_reward_loops_close_popup_before_clicking_reward():
    src = (ROOT / 'tasks/Component/GeneralBattle/general_battle.py').read_text(encoding='utf-8')
    for fn, click in (
        ('battle_wait', 'self.appear_then_click(self.I_REWARD, action=action_click, interval=1.5)'),
        ('battle_wait_v2', 'self.click(action_click, interval=1.5)'),
    ):
        body = src.split(f'def {fn}')[1].split('\n    def ')[0]
        check(f'{fn} 里先关「时运加成」弹窗', 'I_EVENT_SOUL_CLOSE' in body)
        check(f'{fn} 里关弹窗在点奖励之前',
              body.index('I_EVENT_SOUL_CLOSE') < body.index(click))

    pages = (ROOT / 'tasks/GameUi/default_pages.py').read_text(encoding='utf-8')
    hook = pages.split('def handle_battle_reward_page')[1].split('\npage_reward')[0]
    check('page_reward 的进入 hook 也认弹窗', 'I_EVENT_SOUL_CLOSE' in hook)


def test_orochi_override_also_closes_popup():
    """八岐大蛇是活动副本，但它的战斗等待是重写的（没走 general_battle.battle_wait），
    2026-11-28 16:06 第一次修漏了这里，号A 照样 C_REWARD 连点 9 次。"""
    src = (ROOT / 'tasks/Orochi/script_task.py').read_text(encoding='utf-8')
    body = src.split('def battle_wait')[1].split('\n    def ')[0]
    check('Orochi 重写的 battle_wait 也认弹窗', 'I_EVENT_SOUL_CLOSE' in body)
    check('Orochi 里关弹窗在点奖励之前',
          body.index('I_EVENT_SOUL_CLOSE') < body.index('self.click(action_click, interval=1.5)'))


if __name__ == '__main__':
    for case in [v for k, v in sorted(globals().items()) if k.startswith('test_')]:
        print(case.__name__)
        case()
    print('\n%d failed' % len(FAILS))
    sys.exit(1 if FAILS else 0)
