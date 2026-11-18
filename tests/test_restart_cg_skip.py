# This Python file uses the following encoding: utf-8
"""
YYS-cg-skip-patch v2 / YYS-restart-survive-patch 回归用例。

v1 定点盲戳 (1166,56) 造成两个死局（2026-11-18 实机）：
  * CG 期间「跳过」不显示，戳黑边里的按钮位置什么也不发生 -> CG 白播到看门狗；
  * 登录页上 (1166,56) 落在「用户协议与隐私政策」，戳它会弹出「用户中心」把
    I_LOGIN_8 永久挡住，脚本认不出页面只能空转。
跑法：python tests/test_restart_cg_skip.py
"""
import sys
from pathlib import Path
from types import SimpleNamespace

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tasks.Restart.login import LoginHandler, CG_TAP_LIMIT  # noqa: E402

FAILS = []


def check(name, cond):
    if cond:
        print(f'  ok   {name}')
    else:
        FAILS.append(name)
        print(f'  FAIL {name}')


def handler(image):
    """只要 in_opening_cg 需要的部分：device.image。"""
    h = LoginHandler.__new__(LoginHandler)
    h.device = SimpleNamespace(image=image)
    return h


def frame(top=0, bottom=0, middle=120):
    """1280x720 RGB：上下黑条 + 中间有内容的信箱式 CG 帧。"""
    im = np.zeros((720, 1280, 3), dtype=np.uint8)
    im[:] = middle
    im[0:80] = top
    im[640:720] = bottom
    return im


def test_cg_letterbox_detected():
    h = handler(frame())
    check('CG（上下纯黑边）识别为 CG', h.in_opening_cg() is True)


def test_normal_pages_not_cg():
    # 实机 25 张真实游戏帧里最暗的两张是 top=21.3/bot=24.2 和 23.0/24.1，
    # 阈值 15 两边都有余量；这里按实测最暗值造负样本
    for name, im in [('明亮页面', frame(top=102, bottom=176)),
                     ('实机最暗游戏帧 1', frame(top=21, bottom=24)),
                     ('实机最暗游戏帧 2', frame(top=23, bottom=24)),
                     ('只有上边黑', frame(top=0, bottom=120)),
                     ('只有下边黑', frame(top=120, bottom=0)),
                     ('无截图', None)]:
        h = handler(im)
        check(f'{name} 不判为 CG', h.in_opening_cg() is False)


def test_cg_tap_point_is_inside_movie():
    # 戳点必须在画面本体里（黑边戳不到东西），且绝不能是 v1 那个登录页右上角
    x, y = LoginHandler.CG_TAP_X, LoginHandler.CG_TAP_Y
    check('戳点不在上黑边 (y>=80)', y >= 80)
    check('戳点不在下黑边 (y<640)', y < 640)
    check('戳点不是 v1 的 (1166,56)', (x, y) != (1166, 56))
    check('CG_TAP_LIMIT 有上限', 0 < CG_TAP_LIMIT <= 60)


def test_v1_blind_tap_gone():
    src = (ROOT / 'tasks/Restart/login.py').read_text(encoding='utf-8')
    check('源码里不再有盲戳 (1166,56)', 'Tap CG skip spot (1166,56)' not in src)
    check('源码里不再有 device.click(x=1166, y=56)', 'self.device.click(x=1166, y=56)' not in src)
    check('不再用 cg_logged_in 关门（CG 也会在点完进入游戏之后播）', 'cg_logged_in' not in src)


def test_login_giveup_keeps_process_alive():
    # RequestHumanTakeover 在 script.py:655 是 exit(1)：实例进程没了，要人手动点启动
    # （11-17 停 6 小时、11-18 停 5h41m）。GameStuckError 走 script.py:620，会 task_call Restart。
    src = (ROOT / 'tasks/Restart/login.py').read_text(encoding='utf-8')
    tail = src.split('Login failed more than 3')[1]
    check('放弃时抛 GameStuckError 而不是 RequestHumanTakeover',
          'raise GameStuckError' in tail and 'raise RequestHumanTakeover' not in tail)


def test_assets_present():
    import tasks.Restart.assets as A
    for name in ('I_LOGIN_CG_SKIP', 'I_LOGIN_USER_CENTER', 'C_LOGIN_USER_CENTER_CLOSE'):
        rule = getattr(A.RestartAssets, name, None)
        check(f'{name} 已定义', rule is not None)
    skip = A.RestartAssets.I_LOGIN_CG_SKIP
    uc = A.RestartAssets.I_LOGIN_USER_CENTER
    for rule, label in ((skip, '跳过'), (uc, '用户中心')):
        p = ROOT / rule.file.replace('./', '')
        check(f'{label} 素材文件存在: {p.name}', p.is_file())
        check(f'{label} roi_back 包住 roi_front',
              rule.roi_back[0] <= rule.roi_front[0]
              and rule.roi_back[1] <= rule.roi_front[1]
              and rule.roi_back[0] + rule.roi_back[2] >= rule.roi_front[0] + rule.roi_front[2]
              and rule.roi_back[1] + rule.roi_back[3] >= rule.roi_front[1] + rule.roi_front[3])
    # 关闭按钮要在弹窗右上角，不能跑到别的地方
    close = A.RestartAssets.C_LOGIN_USER_CENTER_CLOSE
    cx, cy = close.roi_front[0] + close.roi_front[2] // 2, close.roi_front[1] + close.roi_front[3] // 2
    check(f'用户中心 X 点击点合理 ({cx},{cy})', 1000 <= cx <= 1080 and 115 <= cy <= 160)


if __name__ == '__main__':
    for fn in [v for k, v in sorted(globals().items()) if k.startswith('test_')]:
        print(fn.__name__)
        fn()
    print('\n%d failed' % len(FAILS))
    sys.exit(1 if FAILS else 0)
