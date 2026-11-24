# This Python file uses the following encoding: utf-8
"""
YYS-screen-asleep-patch 回归用例。

红窝/redroid 息屏后 `screencap` 是一张纯黑图（mean=0.0），而
`input tap` / `am start` 都唤不醒它，只有 `input keyevent 224` 可以
（2026-11-24 在 192.168.1.206:5555 实测：keyevent 26 -> mean 0.00 / mWakefulness=Asleep
 -> tap 640,360 -> 仍 Asleep / mean 0.00 -> keyevent 224 -> Awake）。

息屏是单向死局，而且会被「信箱式 CG」启发式认成开场 CG 无限干戳：
  * 上下黑边满足 -> in_opening_cg() 为真 -> 戳画面本体 40 次 -> 等 300s -> 三连败
  -> Restart -> App start（不唤醒）-> 又黑，每轮 739s，11-20/21/22/23 反复发生；
  * 11-23 21:03 起 号B 直接停 14 小时 45 分（进程 exit 后没人拉起）。

跑法：python tests/test_screen_asleep.py
"""
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from module.base.timer import Timer  # noqa: E402
from module.device.screenshot import Screenshot  # noqa: E402
from tasks.Restart.login import LoginHandler  # noqa: E402

FAILS = []


def check(name, cond):
    if cond:
        print(f'  ok   {name}')
    else:
        FAILS.append(name)
        print(f'  FAIL {name}')


def black_frame():
    """息屏截图：整张纯黑（实测 mean=0.00）。"""
    return np.zeros((720, 1280, 3), dtype=np.uint8)


def cg_frame(middle=46):
    """
    真 CG 帧：上下纯黑边 + 中间画面带。实测 mid=46.2 / 67.8（.ops/backups/cg-skip-button-*.png），
    纯黑图 mid=0.0，登录页 mid=149.7。
    """
    im = np.zeros((720, 1280, 3), dtype=np.uint8)
    im[:] = middle
    im[0:80] = 0
    im[640:720] = 0
    return im


def login_page(top=89, bottom=178, middle=149):
    im = np.zeros((720, 1280, 3), dtype=np.uint8)
    im[:] = middle
    im[0:80] = top
    im[640:720] = bottom
    return im


def handler(image):
    h = LoginHandler.__new__(LoginHandler)
    h.device = SimpleNamespace(image=image)
    return h


class FakeScreenshot(Screenshot):
    """只保留 screenshot() 流程需要的部分，方法全部打桩。"""

    def __init__(self, frames):
        self._frames = list(frames)
        self._screenshot_interval = Timer(0)
        self._wakeup_interval = Timer(30)
        self.wake_calls = []
        self.serial = '127.0.0.1:5555'
        self.config = SimpleNamespace(
            script=SimpleNamespace(
                device=SimpleNamespace(screenshot_method='ADB'),
                error=SimpleNamespace(save_error=False),
            )
        )

    def screenshot_adb(self):
        return self._frames.pop(0) if self._frames else black_frame()

    def adb_shell(self, cmd, **kwargs):
        self.wake_calls.append(list(cmd) if not isinstance(cmd, str) else cmd)
        return ''

    def uninstall_minicap(self):
        raise AssertionError('不该走 minicap 分支')

    is_mumu_family = False


def test_black_screen_is_not_opening_cg():
    # 这一条是本次修的核心：纯黑不能当成 CG，否则会无限干戳
    check('纯黑截图不判为 CG', handler(black_frame()).in_opening_cg() is False)
    check('上下黑但有画面内容 -> 仍算 CG', handler(cg_frame()).in_opening_cg() is True)
    check('登录页不判为 CG', handler(login_page()).in_opening_cg() is False)
    check('无截图不判为 CG', handler(None).in_opening_cg() is False)


def test_cg_content_threshold_margins():
    # 阈值 20：真 CG 实测 46.2/67.8（余量 >2x），纯黑 0.0（余量 20）
    check('CG_CONTENT_MIN 落在 1..46 之间', 1 <= LoginHandler.CG_CONTENT_MIN <= 40)
    check('mid 刚好到阈值 -> CG', handler(cg_frame(middle=LoginHandler.CG_CONTENT_MIN)).in_opening_cg() is True)
    check('mid 略低于阈值 -> 不是 CG',
          handler(cg_frame(middle=LoginHandler.CG_CONTENT_MIN - 1)).in_opening_cg() is False)


def test_check_screen_black_does_not_latch():
    # 上游是「查过一次就永久关掉」，于是跑几小时后息屏没人发现
    s = FakeScreenshot([])
    s.image = black_frame()
    check('纯黑 -> False（要重拍/唤醒）', s.check_screen_black() is False)
    check('纯黑第二次仍然是 False（没被闩死）', s.check_screen_black() is False)
    s.image = cg_frame()
    check('正常画面 -> True', s.check_screen_black() is True)
    s.image = black_frame()
    check('恢复正常后再息屏仍能发现', s.check_screen_black() is False)


def test_wake_up_sends_keyevent_224_with_rate_limit():
    s = FakeScreenshot([])
    check('第一次唤醒发 keyevent 224', s._wake_up_screen() is True)
    check('发的确实是 224', s.wake_calls == [['input', 'keyevent', '224']])
    check('30s 内不重复发', s._wake_up_screen() is False)
    check('限频期内没有多发命令', len(s.wake_calls) == 1)


def test_wake_up_survives_adb_error():
    s = FakeScreenshot([])

    def boom(cmd, **kwargs):
        raise RuntimeError('adb gone')

    s.adb_shell = boom
    check('adb 异常不抛出（返回 False 交给上层重拍）', s._wake_up_screen() is False)


def test_screenshot_retries_after_waking():
    # 第一次拍到纯黑 -> 唤醒 -> 重拍拿到真画面
    s = FakeScreenshot([black_frame(), cg_frame()])
    image = s.screenshot()
    check('返回的不是黑图', float(image.mean()) > 0)
    check('过程中发过唤醒', s.wake_calls == [['input', 'keyevent', '224']])


def test_screenshot_gives_up_after_three_tries():
    # 一直黑也不要死循环
    s = FakeScreenshot([black_frame()] * 10)
    image = s.screenshot()
    check('三次尝试后返回（不无限重拍）', float(image.mean()) == 0.0)
    check('只唤醒了一次（限频生效）', len(s.wake_calls) == 1)


def test_no_pointless_retries_when_wake_rate_limited():
    # 唤醒 30s 限频：第一次黑会「唤醒+重拍」，之后同一窗口内再黑就别重拍了
    # （CG 淡入淡出时的近黑帧 sum<1 也会走这条路，实测 5s 能刷 20 多条告警）
    calls = []
    s = FakeScreenshot([black_frame()] * 6)
    real = s.screenshot_adb
    s.screenshot_adb = lambda: (calls.append(1), real())[1]
    image = s.screenshot()
    check('第一次黑 -> 唤醒后重拍一次就停', len(calls) == 2)
    check('返回的仍是黑图（不假装成功）', float(image.mean()) == 0.0)


def test_near_black_counts_as_asleep():
    # 实测息屏帧是 (0.0,0.0,0.0)，但 redroid 偶尔给 0.167/0.308 的近黑帧。
    # get_color 返回通道均值，sum<1 即判定为黑（与上游一致）。
    s = FakeScreenshot([])
    im = np.zeros((720, 1280, 3), dtype=np.uint8)
    im[0:10, 0:10] = 60       # 极少数亮像素 -> 通道均值 ~0.007（实测见过 0.167/0.308）
    s.image = im
    check('近黑帧（sum<1）也算黑', s.check_screen_black() is False)
    im2 = np.zeros((720, 1280, 3), dtype=np.uint8)
    im2[:] = 2                # 通道均值 2.0 -> sum=6，不算黑
    s.image = im2
    check('全图均匀暗灰（sum>1）不算睡屏', s.check_screen_black() is True)


def test_keep_screen_on_sets_screen_off_timeout():
    from module.device.device import Device
    calls = []

    def adb_shell(cmd, **kwargs):
        calls.append(list(cmd) if not isinstance(cmd, str) else cmd)
        return '2147483647'

    fake = SimpleNamespace(adb_shell=adb_shell)
    Device.keep_screen_on(fake)
    check('写入了 screen_off_timeout=2147483647',
          ['settings', 'put', 'system', 'screen_off_timeout', '2147483647'] in calls)


def test_device_init_calls_keep_screen_on():
    src = (ROOT / 'module/device/device.py').read_text(encoding='utf-8')
    body = src.split('def __init__')[1].split('\n    def ')[0]
    check('Device.__init__ 调用了 keep_screen_on()', 'self.keep_screen_on()' in body)


if __name__ == '__main__':
    started = time.time()
    for case in [v for k, v in sorted(globals().items()) if k.startswith('test_')]:
        print(case.__name__)
        case()
    print('\n%d failed (%.1fs)' % (len(FAILS), time.time() - started))
    sys.exit(1 if FAILS else 0)
