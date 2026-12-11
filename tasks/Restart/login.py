# This Python file uses the following encoding: utf-8
# @author runhey
# github https://github.com/runhey
import random
from module.base.timer import Timer
from module.exception import RequestHumanTakeover, GameTooManyClickError, GameStuckError
from module.logger import logger
from tasks.Restart.assets import RestartAssets
from tasks.GameUi.assets import GameUiAssets
from tasks.Component.SwitchAccount.assets import SwitchAccountAssets
from tasks.Component.GeneralBuff.assets import GeneralBuffAssets
from tasks.base_task import BaseTask
import time

# 登录期间 MPay 弹窗「关掉又重弹」的容忍上限，超过说明回车已走不出去，交 Restart 重建
DESKTOP_MPAY_CLOSE_LIMIT = 5

# YYS-update-confirm-patch: 客户端强制更新弹窗最多点几次「确定」（同一个控件点 10 次会被
# device.click_record 判成 GameTooManyClickError，宁可少点几次让它超时重启）
UPDATE_CONFIRM_MAX_CLICK = 3
# 125.8MB 资源包在局域网一般 1-2 分钟下完；给 10 分钟兜底，超时就交回看门狗
UPDATE_DOWNLOAD_TIMEOUT = 600


# 开场 CG 唤出「跳过」最多戳几次：一次成功只要 1 戳（浮现后模板点），给 40 次是
# 因为戳一次只隔 1.5s，40 戳 = 60s，再多说明不是 CG 的问题，不如退回干等
CG_TAP_LIMIT = 40


class LoginHandler(BaseTask, RestartAssets, GameUiAssets, GeneralBuffAssets):
    character: str

    # 开场 CG 是信箱式：上下各一条纯黑边。实测 4 张 CG 帧黑边 mean=0.0，
    # 而 25 张真实游戏帧（庭院/详情页/登录页/战斗）最差也有 21.3，两边都有余量。
    CG_BAR_LIMIT = 15
    # 但「上下全黑」本身不够：红窝/redroid 息屏后 screencap 就是一张纯黑图（mean=0.0），
    # 上下黑、中间也黑，会把这个死局误判成 CG 而无限干戳（11-14 起 号B 就是这么卡的）。
    # 所以再要求中间画面带里真有内容：实测真 CG 帧 mid=46.2/67.8，纯黑图 mid=0.0，
    # 登录页 mid=149.7。取 20 留足余量；万一 CG 正在淡入淡出（mid<20），最坏也只是
    # 少戳一帧，1.5s 后下一帧正常 —— 不会比上游「干等」更差。
    CG_CONTENT_MIN = 20
    # CG 本体画面区域中心（1280x720，黑边之外）：只有戳这里才会浮现「跳过」
    CG_TAP_X = 640
    CG_TAP_Y = 360

    def __init__(self, *wargs, **kwargs):
        super().__init__(*wargs, **kwargs)
        self.character = self.config.restart.login_character_config.character
        self.O_LOGIN_SPECIFIC_SERVE.keyword = self.character
        # self.specific_usr = kwargs['config'].

    def _handle_client_update(self) -> bool:
        """
        客户端「版本已更新，需要下载额外资源」确认弹窗。

        上游没有这个弹窗的处理：登录循环一直在等 I_LOGIN_8，60s 后被看门狗判卡死 →
        重启客户端 → 又是同一弹窗 → 3 次后 Request human takeover（2026-11-11 两台都栽在这）。
        这里点「确定」开始下载；下载期间画面认不出页面，就持续清看门狗，
        等客户端自己重启回登录页再交回原流程。

        :return: True: 已经处理，调用方应 continue（不要再去识别其他页面）
        """
        if getattr(self, '_update_clicks', 0) < UPDATE_CONFIRM_MAX_CLICK:
            if self.appear_then_click(self.I_UPDATE_CONFIRM, interval=3):
                self._update_clicks = getattr(self, '_update_clicks', 0) + 1
                self._update_dl_timer = Timer(UPDATE_DOWNLOAD_TIMEOUT).start()
                logger.info(f'Client update: click confirm #{self._update_clicks}, downloading resources')
                self.device.stuck_record_clear()
                return True
            if getattr(self, '_update_dl_timer', None) is None:
                return False

        dl_timer = getattr(self, '_update_dl_timer', None)
        if dl_timer is None or dl_timer.reached():
            return False

        # 下载完成：客户端自己重启回登录页（或直接落到庭院），把流程交回去
        # YYS-login-badge-patch: 登录页的「适龄提示」徽章随客户端版本变（8+/16+），
        # 这里也要两个都认，否则下完资源后永远等不到「下载完成」
        if self.appear(self.I_LOGIN_8) or self.appear(self.I_LOGIN_8_16) or self.appear(self.I_BUFF_1):
            self._update_dl_timer = None
            clicked = getattr(self, '_update_clicks', 0)
            self._update_clicks = 0
            if clicked:
                # YYS-update-confirm-patch: 热更下来的资源要客户端重启才干净生效。
                # 实测下完不重启，约 1 分钟后进战斗就闪退（2026-11-11 号A 11:40）。
                logger.info('Client update: download finished, restart client to apply resources')
                self.device.app_stop()
                self.device.app_start()
                self.device.stuck_record_clear()
            self.device.stuck_record_add('LOGIN_CHECK')
            logger.info('Client update: download finished, back to normal login flow')
            return False
        # 下载期间客户端挂掉就别干等，交回原流程 app_start
        if not hasattr(self, '_update_probe_timer'):
            self._update_probe_timer = Timer(5)
        if self._update_probe_timer.reached_and_reset() and not self.device.app_is_running():
            self._update_dl_timer = None
            self._update_clicks = 0      # 下一次拉起客户端时重新允许点「确定」
            logger.warning('Client update: game process gone during download')
            return False

        self.device.stuck_record_clear()
        return True

    def in_opening_cg(self) -> bool:
        """
        当前画面是不是开场 CG（用上下两条纯黑信箱边判定）。
        只认 CG 才允许戳屏幕，避开 v1 在登录页盲戳误触「用户协议」的死局。
        上下黑还不够：息屏后整张截图都是纯黑，那也会满足「上下黑」，必须再要求
        中间画面带里有内容，否则息屏死局会被当成 CG 无限戳下去。
        """
        image = self.device.image
        if image is None:
            return False
        return (float(image[0:80].mean()) < self.CG_BAR_LIMIT
                and float(image[640:720].mean()) < self.CG_BAR_LIMIT
                and float(image[200:520].mean()) >= self.CG_CONTENT_MIN)

    def _app_handle_login(self) -> bool:
        """
        最终是在庭院界面
        :return:
        """
        logger.hr('App login')
        self.device.stuck_record_add('LOGIN_CHECK')

        confirm_timer = Timer(1.5, count=2).start()
        orientation_timer = Timer(10)
        cg_timer = Timer(1.5)            # YYS-cg-skip-patch v2: 唤出「跳过」的限频
        cg_taps = 0                      # 最多这么多戳，之后退回上游行为（纯等）
        login_success = False
        # 本次登录已处理过的 MPay 弹窗次数，用于给「关掉又重弹」封顶
        popup_handled = 0

        def handle_desktop_login_popup() -> bool:
            """登录期间处理 MPay 弹窗，返回是否刚关闭了弹窗。

            MPay 是独立顶层窗口，主窗口截图识别不到，只能按 HWND 枚举检查。
            """
            nonlocal popup_handled
            if not self.device.is_desktop or not self.device.find_desktop_login_popup():
                return False
            popup_handled += 1
            if popup_handled > DESKTOP_MPAY_CLOSE_LIMIT:
                raise GameStuckError(
                    f'Desktop MPay login popup reappeared more than {DESKTOP_MPAY_CLOSE_LIMIT} times')
            if not self.device.desktop_confirm_login_popup():
                # 弹窗可能恰好在确认函数最后一次枚举后自行关闭，重新确认避免误判卡死
                if not self.device.find_desktop_login_popup():
                    return True
                # 弹窗仍存活时不能继续识别页面，否则 MPay 会被当成未知页面
                raise GameStuckError('Desktop MPay login popup cannot be closed')
            return True

        while 1:
            # MPay 可能在启动后、重登时或登录中途反复出现，每轮都要处理
            if handle_desktop_login_popup():
                continue
            # Watch device rotation
            if not login_success and orientation_timer.reached():
                # Screen may rotate after starting an app
                self.device.get_orientation()
                orientation_timer.reset()

            self.device.screenshot()
            # 截图与窗口枚举有竞态，截图后再查一次，避免刚出现的 MPay 进入图像识别
            if handle_desktop_login_popup():
                continue
            # https://github.com/runhey/OnmyojiAutoScript/pull/1761
            if not self.device.check_screen_size_sample():
                continue
            self._burst()

            # YYS-update-confirm-patch: 客户端「版本已更新，需下载额外资源」弹窗（必须先于其它页面识别）
            if self._handle_client_update():
                continue

            # YYS-cg-skip-patch v2: 开场 CG（超鬼王剧情动画）会插在登录页之前，也会插在点完「进入游戏」之后。
            # v1 定点盲戳 (1166,56) 是错的：CG 期间「跳过」根本不显示，戳那里什么也不发生；
            # 而登录页上 (1166,56) 正好落在「用户协议与隐私政策」的点击区，戳它会弹出「用户中心」
            # 把 I_LOGIN_8 永久挡住（2026-11-18 10:0x 号A 15 戳后就是这个死局；号B 同一天
            # 04:0x 三连败 Request human takeover 后停了 5 小时 41 分）。
            # v2 先认出 CG（信箱式：上下两条纯黑边），再「戳画面本体把跳过唤出来 → 模板点跳过」，
            # 全程不在认不出的页面上乱点。
            if self.appear(self.I_LOGIN_CG_SKIP):
                logger.info('Opening CG: 跳过 visible, click it')
                self.click(self.I_LOGIN_CG_SKIP, interval=1)
                # device.click() 会清掉 stuck record，CG 还要播几帧，把豁免补回去
                self.device.detect_record.add('LOGIN_CHECK')
                continue
            if self.in_opening_cg():
                if not self.device.app_is_running():
                    raise GameStuckError('CG skip: game process gone during login')
                if cg_taps < CG_TAP_LIMIT and cg_timer.reached_and_reset():
                    cg_taps += 1
                    logger.info(f'Opening CG: tap movie area ({self.CG_TAP_X}, {self.CG_TAP_Y}) to reveal 跳过 #{cg_taps}')
                    self.device.click(x=self.CG_TAP_X, y=self.CG_TAP_Y)
                    # 同键攒到 10 次会抛 GameTooManyClickError，这里只留日志不留账
                    self.device.click_record_remove('Click')
                self.device.detect_record.add('LOGIN_CHECK')
                continue

            # YYS-cg-skip-patch v2: 「用户中心」弹窗会把登录页整个挡住，认不出就只能空转到看门狗
            if self.appear(self.I_LOGIN_USER_CENTER):
                logger.info('Close 用户中心 popup blocking the login page')
                self.click(self.C_LOGIN_USER_CENTER_CLOSE, interval=1.5)
                continue

            # 取消继续战斗
            if self.appear_then_click(self.I_UI_CANCEL_SAMLL, interval=0.8):
                logger.info('Cancel continue battle')
                continue
            # 确认进入庭院(优化：先检测加成图标确认在庭院页面，再检测式神录图标)
            if self.appear(self.I_BUFF_1, interval=0.2):
                # 加成图标存在，确认在庭院页面
                if self.appear(self.I_MAIN_GOTO_SHIKIGAMI_RECORDS, interval=0.2):
                    # 式神录图标存在，认为已在庭院
                    if confirm_timer.reached():
                        logger.info('Login to main confirm (buff and shikigami records button appears)')
                        break
                    login_success = True
                else:
                    # 式神录图标不存在，点击展开卷轴
                    if self.click(self.C_LOGIN_SCROLL_CLOSE_AREA, interval=2):
                        logger.info('Click scroll expand area because shikigami records not found')
                        self.screenshot()
                        continue
                    confirm_timer.reset()

            # 网络异常
            # if self.ocr_appear(self.O_LOGIN_NETWORK):
            #     logger.error('Network error')
            #     raise RequestHumanTakeover('Network error')

            # 跳过观看视频
            # if self.ocr_appear_click(self.O_LOGIN_SKIP_1, interval=1):
            #     continue
            # 下载插画
            if self.appear_then_click(self.I_LOGIN_LOAD_DOWN, interval=1):
                logger.info('Download inbetweening')
                continue
            # 不观看视频
            if self.appear_then_click(self.I_UI_CANCEL_SAMLL, interval=0.6):
                logger.info('Close video')
                continue
            # 右上角的红色的关闭
            if self.appear_then_click(self.I_LOGIN_RED_CLOSE, interval=0.6):
                logger.info('Close red close')
                continue
            # 左上角的黄色关闭
            if self.appear_then_click(self.I_LOGIN_YELLOW_CLOSE, interval=0.6):
                logger.info('Close yellow close')
                continue
            # 绑定手机号弹窗
            if self.appear_then_click(self.I_LOGIN_LOGIN_GOTO_BIND_PHONE):
                while 1:
                    self.screenshot()
                    if self.appear_then_click(self.I_UI_CANCEL_SAMLL):
                        logger.info("Close bind phone")
                        break
                continue
            # 关闭各种邀请弹窗(主要时结界卡寄养邀请)
            from tasks.Component.GeneralInvite.assets import GeneralInviteAssets as gia
            if self.appear_then_click(gia.I_I_REJECT, interval=0.8):
                logger.info("reject invites")
                continue
            # 关闭阴阳师精灵提示
            if self.appear_then_click(self.I_LOGIN_LOGIN_ONMYOJI_GENIE):
                logger.info("click onmyoji genie")
                continue
            # mumu模拟器的全新引擎版本
            if self.appear_then_click(self.I_UPDATE_BACKGROUND, interval=2):
                continue
            # 点击屏幕进入游戏
            if self.appear(self.I_LOGIN_SPECIFIC_SERVE, interval=0.6) \
                    and self.ocr_appear_click(self.O_LOGIN_SPECIFIC_SERVE, interval=0.6):
                while True:
                    self.screenshot()
                    if self.appear(self.I_LOGIN_SPECIFIC_SERVE):
                        self.click(self.C_LOGIN_ENSURE_LOGIN_CHARACTER_IN_SAME_SVR, interval=2)
                        continue
                    break
                logger.info('login specific user')
                continue
            
            # 创建角色, 误入新区直接重启
            if self.appear(self.I_CREATE_ACCOUNT):
                logger.warning('Appear create account')
                raise GameStuckError('Appear create account')

            # Handle server selection before checking the rating badge because the new-server icon can shift it.
            if self.appear(self.I_CHARACTARS, interval=1):
                logger.info('误入区服设置')
                # https://github.com/runhey/OnmyojiAutoScript/issues/585
                self.device.click(x=106, y=535)
                
            # 点击’进入游戏‘
            # YYS-login-badge-patch: 2026-11-25 客户端更新（2.8.85.2408650）后，登录页左下角的
            # 「适龄提示」徽章从绿色 8+ + x=178 换成了橙色 16+ + x=13，旧 I_LOGIN_8 匹配分
            # 掉到 0.58（阈值 0.8）。它是「现在在登录页」的闸门，认不出来就一切都不做：
            # 两台号都卡在 Waiting for {'LOGIN_CHECK'}，300s 看门狗 → 重启客户端 → 又卡，
            # 每轮 634s 无限循环（09:57 / 10:08 / 10:19 号A，10:07 / 10:17 号B）。
            # 合并后三个模板都认（8+ / 8_16 / 16）：
            # 徽章内容与位置随客户端版本变，少认一个就又卡回 Waiting for LOGIN_CHECK。
            # 上游 #34 用的是 I_LOGIN_16，本地用 I_LOGIN_8_16，两者并存。
            if not (self.appear(self.I_LOGIN_8) or self.appear(self.I_LOGIN_8_16) or self.appear(self.I_LOGIN_16)):
                # 不在登录页也不是 CG（资源校验/登录中之类）：保持上游行为干等。
                # 开场 CG 已在上面单独处理，这里不再盲戳。
                continue

            # 登录体验服时，点击“进入游戏”速度过快，可能会出现体验服的弹窗
            if self.appear(self.I_EARLY_SERVER):
                if self.appear_then_click(self.I_EARLY_SERVER_CANCEL):
                    logger.info('Cancel switch from early server to normal server')
                    continue
            if self.ocr_appear_click(self.O_LOGIN_ENTER_GAME_ORIGIN, interval=3) or self.ocr_appear_click(self.O_LOGIN_ENTER_GAME, interval=3):
                self.wait_until_appear(self.I_LOGIN_SPECIFIC_SERVE, True, wait_time=5)
                continue

        return login_success

    def app_handle_login(self) -> bool:
        for _ in range(2):
            self.device.stuck_record_clear()
            self.device.click_record_clear()
            try:
                self._app_handle_login()
                # 桌面：登录成功后标记登录态，app_is_running 才会判定为已在游戏中
                if self.device.is_desktop:
                    self.device.desktop_mark_logged_in()
                if self.config.restart.harvest_config.enable:
                    self.harvest()
                return True
            except (GameTooManyClickError, GameStuckError) as e:
                logger.warning(e)
                self.device.app_stop()
                self.device.app_start()
                continue

        logger.critical('Login failed more than 3')
        logger.critical('Onmyoji server may be under maintenance, or you may lost network connection')
        # YYS-restart-survive-patch: 原本抛 RequestHumanTakeover，而 script.py:655 对它的处理是
        # exit(1) —— 整个实例进程直接没了，不会自动再来，直到人手动点「启动」。
        # 实测代价：2026-11-17 04:12 号B 停了 6 小时，2026-11-18 04:12 又停 5 小时 41 分。
        # 改抛 GameStuckError 走 script.py:620：通知照发、10s 后重新 task_call Restart、进程活着，
        # 维护结束/网络恢复时能自己爬起来。
        raise GameStuckError('Login failed more than 3 times')

    def harvest(self):
        """
        获得奖励
        :return: 如果没有发现任何奖励后退出
        """
        logger.hr('Harvest')
        timer_harvest = Timer(5)  # 如果连续5秒没有发现任何奖励，退出
        skip_default = False
        courtyard_affairs_done = False  # 庭院事务只执行一次
        while 1:
            self.device.screenshot()
            # https://github.com/runhey/OnmyojiAutoScript/pull/1761
            if not self.device.check_screen_size_sample():
                continue
            self._burst()

            # 获得插画：全屏弹窗，没有关闭控件。弹窗会遮挡后续所有识别，
            if self.appear(self.I_UI_SHARE, interval=0.5):
                logger.info('Close illustration popup')
                if self.device.is_desktop:
                    self.device.click(x=80, y=60)
                else:
                    self.device.adb_shell(['input', 'keyevent', '4'])
                timer_harvest.reset()
                continue

            # 点击'获得奖励'
            if self.ui_reward_appear_click():
                timer_harvest.reset()
                continue
            # 获得奖励
            if self.appear_then_click(self.I_UI_AWARD, interval=0.2):
                timer_harvest.reset()
                continue
            # 偶尔会打开到聊天频道
            if self.appear_then_click(self.I_HARVEST_CHAT_CLOSE, interval=1):
                timer_harvest.reset()
                continue
            # 偶尔会进入其他页面
            # 左上角的黄色关闭
            if self.appear_then_click(self.I_LOGIN_YELLOW_CLOSE, interval=0.6):
                timer_harvest.reset()
                logger.info('Close yellow close')
                continue
            # 关闭宠物小屋
            if self.appear_then_click(self.I_HARVEST_BACK_PET_HOUSE, interval=0.6):
                timer_harvest.reset()
                logger.info('Close yellow close')
                continue
            # 御魂溢确认
            if self.appear_then_click(self.I_UI_CONFIRM_SAMLL, interval=2.5):
                timer_harvest.reset()
                skip_default = True
                logger.info('Soul overflow')
                continue
            # 关闭姿度出现的蒙版
            if self.appear(self.I_HARVEST_ZIDU, interval=1):
                timer_harvest.reset()
                self.I_HARVEST_ZIDU.roi_front[0] -= 200
                self.I_HARVEST_ZIDU.roi_front[1] -= 200
                if self.click(self.I_HARVEST_ZIDU, interval=2):
                    logger.info('Close zidu')
                continue

            # 庭院事务
            if self.config.restart.harvest_config.enable_courtyard_affairs and not courtyard_affairs_done:
                self.harvest_courtyard_affairs()
                timer_harvest.reset()
                courtyard_affairs_done = True
                continue
            # 勾玉
            if self.appear_then_click(self.I_HARVEST_JADE, interval=1.5):
                timer_harvest.reset()
                continue
            # 签到
            if self.appear_then_click(self.I_HARVEST_SIGN, interval=1.5):
                self.wait_until_appear(self.I_HARVEST_SIGN_2, wait_time=2)
                timer_harvest.reset()
                continue
            # 某些活动的特殊签到，有空看到就删掉
            if self.appear_then_click(self.I_HARVEST_SIGN_3, interval=0.7):
                timer_harvest.reset()
                continue
            if self.appear_then_click(self.I_HARVEST_SIGN_4, interval=1):
                timer_harvest.reset()
                continue
            if self.appear_then_click(self.I_HARVEST_SIGN_2, interval=1.5):
                self.wait_until_appear(self.I_LOGIN_RED_CLOSE, wait_time=2)
                timer_harvest.reset()
                continue
            # 999天的签到福袋
            if self.appear_then_click(self.I_HARVEST_SIGN_999, interval=1.5):
                timer_harvest.reset()
                continue
            # 判断是否勾选了收取邮件（不收取邮件可以查看每日收获）
            if not skip_default and self.config.restart.harvest_config.enable_mail and self.harvest_mail():
                timer_harvest.reset()
                continue
            if self.appear_then_click(self.I_HARVEST_AP, interval=1, threshold=0.7):
                timer_harvest.reset()
                continue
            # 御魂觉醒加成
            if self.appear_then_click(self.I_HARVEST_SOUL, interval=1):
                timer_harvest.reset()
                continue
            # 寮包
            if self.appear_then_click(self.I_HARVEST_GUILD_REWARD, interval=2):
                timer_harvest.reset()
                continue
            # 自选御魂
            if not skip_default and self.appear(self.I_HARVEST_SOUL_1):
                logger.info('Select soul 2')
                self.ui_click(self.I_HARVEST_SOUL_1, stop=self.I_HARVEST_SOUL_2)
                self.ui_click(self.I_HARVEST_SOUL_2, stop=self.I_HARVEST_SOUL_3, interval=3)
                self.ui_click_until_disappear(click=self.I_HARVEST_SOUL_3)
                timer_harvest.reset()

            # 红色的关闭
            if self.appear(self.I_LOGIN_RED_CLOSE):
                self.click(self.I_LOGIN_RED_CLOSE, interval=2)
                timer_harvest.reset()
                continue
            # 误点击到用户中心
            if self.appear_then_click(self.I_UI_BACK_GRAY, interval=2):
                timer_harvest.reset()
                continue

            # 五秒内没有发现任何奖励，退出
            if not timer_harvest.started():
                timer_harvest.start()
            else:
                if timer_harvest.reached():
                    logger.info('No more reward')
                    return

    def set_specific_usr(self, character: str):
        self.character = character
        self.O_LOGIN_SPECIFIC_SERVE.keyword = character

    def harvest_mail(self) -> bool:
        if not self.appear_multi_scale(self.I_HARVEST_MAIL,scale_range=(0.8, 1.1)) and \
                not self.appear(self.I_HARVEST_MAIL_COPY):
            if not self.appear(self.I_READ_ALL_MAIL):
                return False
        # https://github.com/nearaura/OnmyojiAutoScript/issues/61
        if self.appear(SwitchAccountAssets.I_SA_USER_CENTER_PROFILE) or \
                self.appear(SwitchAccountAssets.I_SA_SWITCH_ACCOUNT_BTN):
            return False
        logger.info('Harvest mail')
        open_mail_timer = Timer(15).start()
        while 1:
            self.screenshot()
            if self.appear(self.I_READ_ALL_MAIL):
                break
            if open_mail_timer.reached():
                logger.warning('Harvest mail page did not open within 15 seconds, skip mail harvest')
                return False
            if self.appear_then_click_multi_scale(self.I_HARVEST_MAIL, interval=1.5, scale_range=(0.8, 1.1)):
                continue
            if self.appear_then_click(self.I_HARVEST_MAIL_COPY, interval=1.5):
                continue
        timeout_timer = Timer(6).start()
        logger.info('Exec harvest mail')
        while 1:
            self.screenshot()
            if timeout_timer.reached():
                break
            if self.appear_then_click(self.I_UI_CONFIRM, interval=0.8):
                break

            if self.appear_then_click(self.I_READ_ALL_MAIL, interval=1.5):
                continue
            if self.appear_then_click(self.I_HARVEST_MAIL_ALL, interval=1.5):
                continue
            if self.appear_then_click(self.I_MAIL_RED_POINT, interval=4):
                continue
        self.ui_click_until_disappear(self.I_LOGIN_RED_CLOSE)
        return True
    
    def harvest_courtyard_affairs(self) -> bool:
        if not self.ui_click_multi_scale(self.I_NOTE, self.I_PAGE, timeout=3, scale_range=(0.8, 1.2)):
            logger.warning('courtyard affairs timeout!')
            return False
        count_success = 0
        while 1:
            self.screenshot()
            if self.appear(self.I_NO_TASKS):
                logger.info('courtyard affairs completed！')
                break
            # 每日六星御魂
            if self.appear_then_click(self.I_HARVEST_SOUL_2, interval=1) \
                    or self.appear_then_click(self.I_HARVEST_SOUL_3, interval=1):
                continue
            # 点击'获得奖励'
            if self.ui_reward_appear_click():
                continue
            # 获得奖励
            if self.appear_then_click(self.I_UI_AWARD, interval=0.2):
                continue
            # 式神满级，是否提取物经验？确定
            if self.appear_then_click(self.I_CONFIRM, interval=1):
                continue

            if self.appear_then_click(self.I_DAILY, interval=1):
                continue
            # 领取成功： 太傻逼了收取结界奖励游戏里面居然没有加上限制
            if self.appear_then_click(self.I_SUCCESS_CLAIMED, interval=1):
                continue
            if self.appear_then_click(self.I_SKIP):# 万花牌跳过
                continue
            if self.appear_then_click(self.I_LOGIN_RED_CLOSE, interval=1):# 万花牌X
                continue
            # 一键完成
            if count_success >= 3:
                logger.info(f'Click complete tasks {count_success} times')
                break
            if self.appear_then_click(self.I_COMPLETE_TASKS, interval=2.3):
                count_success += 1
                continue
        return True
