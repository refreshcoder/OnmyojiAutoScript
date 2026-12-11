import os
import time
from collections import deque
from datetime import datetime
from pathlib import Path

import cv2
import numpy as np
from PIL import Image

from module.base.decorator import cached_property
from module.base.timer import Timer
from module.base.utils import get_color, image_size, limit_in, save_image
from module.device.env import IS_WINDOWS
from module.device.method.adb import Adb
from module.device.method.windows import Window
from module.device.method.droidcast import DroidCast
from module.device.method.scrcpy import Scrcpy
from module.device.method.nemu_ipc import NemuIpc
from module.exception import RequestHumanTakeover, ScriptError
from module.logger import logger


class Screenshot(Adb, DroidCast, Scrcpy, Window, NemuIpc):
    _screen_size_checked = False
    _minicap_uninstalled = False
    _screenshot_interval = Timer(0.1)
    # YYS-screen-asleep-patch: 唤醒限频。息屏时每张截图都是黑的，不限频会每次重拍都发
    # 一个 keyevent；30s 足够把「真的息屏」和「偶发黑帧」区分开。
    _wakeup_interval = Timer(30)
    _last_save_time = {}
    image: np.ndarray

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if IS_WINDOWS:
            super(Window, self).__init__(*args, **kwargs)

    @cached_property
    def screenshot_methods(self):
        return {
            'ADB': self.screenshot_adb,
            'ADB_nc': self.screenshot_adb_nc,
            'uiautomator2': self.screenshot_uiautomator2,
            # 'aScreenCap': self.screenshot_ascreencap,
            # 'aScreenCap_nc': self.screenshot_ascreencap_nc,
            'DroidCast': self.screenshot_droidcast,
            'DroidCast_raw': self.screenshot_droidcast_raw,
            'scrcpy': self.screenshot_scrcpy,
            'window_background': self.screenshot_window_background if IS_WINDOWS else None,
            'nemu_ipc': self.screenshot_nemu_ipc
        }

    def screenshot(self):
        """
        Returns:
            np.ndarray:
        """
        self._screenshot_interval.wait()
        self._screenshot_interval.reset()

        for _ in range(3):
            method = self.screenshot_methods.get(
                self.config.script.device.screenshot_method,
                self.screenshot_adb  # 第二个参数默认的是screenshot_adb
            )
            self.image = method()

            # if self.config.Emulator_ScreenshotDedithering:
            #     # This will take 40-60ms
            #     cv2.fastNlMeansDenoising(self.image, self.image, h=17, templateWindowSize=1, searchWindowSize=2)
            # self.image = self._handle_orientated_image(self.image)

            # if self.config.Error_SaveError:
            if self.config.script.error.save_error:
                self.screenshot_deque.append({'time': datetime.now(), 'image': self.image})

            if not self.check_screen_size():
                continue
            if self.check_screen_black():
                break

            # YYS-screen-asleep-patch: 纯黑截图 = 模拟器息屏了，先唤醒再重拍。
            # 红窝/redroid 息屏后 screencap 就是一张全黑图，而 input tap / am start 都
            # 唤不醒（实测 keyevent 26 息屏 -> tap 640,360 -> 仍 Asleep、mean=0.00 ->
            # keyevent 224 -> Awake），所以不主动唤醒就会永远黑下去：整个实例停摆
            # 14 小时 45 分（11-23 21:03 号B）就是这么来的。
            if self._wake_up_screen():
                continue
            # 没发唤醒（30s 限频 / adb 异常）就不要再拍：除了 uiautomator2 刚卸掉
            # minicap 需要重拍，其他情况再拍也是黑的，只会刷日志浪费时间。
            # （CG 淡入淡出时的近黑帧 sum<1 也会走到这里，实测 5s 内能刷 20 多条告警）
            if self.config.script.device.screenshot_method == 'uiautomator2':
                continue
            break

        return self.image

    def _wake_up_screen(self) -> bool:
        """
        屏幕疑似熄灭时发 KEYCODE_WAKEUP。

        :return: True 表示刚尝试唤醒过（调用方应重拍），False 表示这次跳过（限频或异常）
        """
        if not self._wakeup_interval.reached():
            return False
        self._wakeup_interval.reset()
        try:
            color = get_color(self.image, area=(0, 0, 1280, 720))
        except Exception:
            color = None
        logger.warning(f'Screenshot is (near) pure black {color}, the emulator screen may be asleep, '
                       f'sending KEYCODE_WAKEUP (224)')
        try:
            self.adb_shell(['input', 'keyevent', '224'])
        except Exception as e:
            # 唤醒失败不要抛：可能是 adb 瞬断，交给上层重拍/重连逻辑
            logger.warning(f'Failed to wake up screen: {e}')
            return False
        time.sleep(1.0)
        return True

    def _handle_orientated_image(self, image):
        """
        Args:
            image (np.ndarray):

        Returns:
            np.ndarray:
        """
        width, height = image_size(self.image)
        if width == 1280 and height == 720:
            return image

        # Rotate screenshots only when they're not 1280x720
        if self.orientation == 0:
            pass
        elif self.orientation == 1:
            image = cv2.rotate(image, cv2.ROTATE_90_COUNTERCLOCKWISE)
        elif self.orientation == 2:
            image = cv2.rotate(image, cv2.ROTATE_180)
        elif self.orientation == 3:
            image = cv2.rotate(image, cv2.ROTATE_90_CLOCKWISE)
        else:
            raise ScriptError(f'Invalid device orientation: {self.orientation}')

        return image

    @cached_property
    def screenshot_deque(self):
        # return deque(maxlen=int(self.config.Error_ScreenshotLength))
        return deque(maxlen=int(self.config.script.error.screenshot_length))

    def save_screenshot(self, genre='items', interval=None, to_base_folder=False):
        """Save a screenshot. Use millisecond timestamp as file name.

        Args:
            genre (str, optional): Screenshot type.
            interval (int, float): Seconds between two save. Saves in the interval will be dropped.
            to_base_folder (bool): If save to base folder.

        Returns:
            bool: True if save succeed.
        """
        now = time.time()
        if interval is None:
            interval = 1  # 可改

        if now - self._last_save_time.get(genre, 0) > interval:
            fmt = 'png'
            file: str = '%s.%s' % (int(now * 1000), fmt)

            folder = Path('./log/screenshots')
            folder.mkdir(parents=True, exist_ok=True)
            file: Path = folder / file
            file = file.resolve()
            # folder = os.path.join(folder, genre)
            # if not os.path.exists(folder):
            #     os.mkdir(folder)

            # file = os.path.join(folder, file)
            self.image_save(file)
            self._last_save_time[genre] = now
            return True
        else:
            self._last_save_time[genre] = now
            return False

    def screenshot_last_save_time_reset(self, genre):
        self._last_save_time[genre] = 0

    def screenshot_interval_set(self, interval=None):
        """
        Args:
            interval (int, float, str):
                Minimum interval between 2 screenshots in seconds.
                Or None for Optimization_ScreenshotInterval, 'combat' for Optimization_CombatScreenshotInterval
        """
        if interval is None:
            origin = self.config.script.optimization.screenshot_interval
            # 分支判断放在夹取之前：写回发生在各自的 clamp 之后，先夹取会按错误的
            # 区间改写用户配置。桌面模式 BitBlt 单帧约 5ms，允许更小间隔
            if getattr(self, 'is_desktop', False):
                interval = limit_in(origin, 0.05, 0.3)
            elif self.config.Emulator_ScreenshotMethod == 'nemu_ipc':
                # nemu_ipc 截图便宜，允许更小默认
                interval = limit_in(origin, 0.1, 0.2)
            else:
                interval = limit_in(origin, 0.1, 0.3)
            if interval != origin:
                logger.warning(f'Optimization.ScreenshotInterval {origin} is revised to {interval}')
                self.config.script.optimization.screenshot_interval = interval
        elif interval == 'combat':
            origin = self.config.script.optimization.combat_screenshot_interval
            if getattr(self, 'is_desktop', False):
                # 桌面模式战斗轮询不受 adb 成本约束，允许更小间隔
                interval = limit_in(origin, 0.1, 1.0)
            else:
                interval = limit_in(origin, 0.3, 1.0)
            if interval != origin:
                logger.warning(f'Optimization.CombatScreenshotInterval {origin} is revised to {interval}')
                self.config.script.optimization.combat_screenshot_interval = interval
        elif isinstance(interval, (int, float)):
            # No limitation for manual set in code
            pass
        else:
            logger.warning(f'Unknown screenshot interval: {interval}')
            raise ScriptError(f'Unknown screenshot interval: {interval}')
        # Screenshot interval in scrcpy is meaningless,
        # video stream is received continuously no matter you use it or not.
        # if self.config.script.device.screenshot_method == 'scrcpy':
        if self.config.script.device.screenshot_method == 'scrcpy':
            interval = 0.1

        if interval != self._screenshot_interval.limit:
            logger.info(f'Screenshot interval set to {interval}s')
            self._screenshot_interval.limit = interval

    def image_show(self, image=None):
        if image is None:
            image = self.image
        Image.fromarray(image).show()

    def image_save(self, file):
        save_image(self.image, file)

    def check_screen_size(self):
        """
        Screen size must be 1280x720.
        Take a screenshot before call.
        """
        if self._screen_size_checked:
            return True

        orientated = False
        for _ in range(2):
            # Check screen size
            width, height = image_size(self.image)
            logger.attr('Screen_size', f'{width}x{height}')
            if width == 1280 and height == 720:
                self._screen_size_checked = True
                return True
            elif not orientated and (width == 720 and height == 1280):
                logger.info('Received orientated screenshot, handling')
                self.get_orientation()
                self.image = self._handle_orientated_image(self.image)
                orientated = True
                width, height = image_size(self.image)
                if width == 720 and height == 1280:
                    logger.info('Unable to handle orientated screenshot, continue for now')
                    return True
                else:
                    continue
            # elif self.config.Emulator_Serial == 'wsa-0':
            #     self.display_resize_wsa(0)
            #     return False
            elif hasattr(self, 'app_is_running') and not self.app_is_running():
                logger.warning('Received orientated screenshot, game not running')
                return True
            else:
                logger.critical(f'Resolution not supported: {width}x{height}')
                logger.critical('Please set emulator resolution to 1280x720')
                raise RequestHumanTakeover

    def check_screen_size_sample(self):
        return self.image.shape  == (720, 1280, 3)

    def check_screen_black(self):
        # YYS-screen-asleep-patch: 上游这里是「查过一次纯黑就永久关掉检查」（_screen_black_checked），
        # 结果是跑了几小时之后息屏没人发现（11-23 号B 就是这样停了 14h45m）。
        # 全图均值只要 ~0.3ms，每次截图都查。
        color = get_color(self.image, area=(0, 0, 1280, 720))
        if sum(color) < 1:
            # if self.config.Emulator_Serial == 'wsa-0':
            #     for _ in range(2):
            #         display = self.get_display_id()
            #         if display == 0:
            #             return True
            #     logger.info(f'Game running on display {display}')
            #     logger.warning('Game not running on display 0, will be restarted')
            #     self.app_stop_uiautomator2()
            #     return False
            if self.config.script.device.screenshot_method == 'uiautomator2':
                logger.warning(f'Received pure black screenshots from emulator, color: {color}')
                logger.warning('Uninstall minicap and retry')
                self.uninstall_minicap()
                return False
            else:
                # YYS-screen-asleep-patch: 这里不再打「Received pure black screenshots」，
                # 因为现在每张截图都查（不再一次闩死），CG 淡入淡出时的近黑帧会把日志刷满；
                # 真正的告警由 _wake_up_screen() 每 30s 一条拍出来（带颜色值）。
                if self.is_mumu_family:
                    if self.config.script.device.screenshot_method == 'DroidCast':
                        self.droidcast_stop()
                    else:
                        logger.warning('If you are using MuMu X, please upgrade to version >= 12.1.5.0')
                return False
        else:
            return True


if __name__ == "__main__":
    s = Screenshot(config="oas1")
    s.screenshot()

    s.image_show()
