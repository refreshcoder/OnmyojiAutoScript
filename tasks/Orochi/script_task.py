# This Python file uses the following encoding: utf-8
# @author runhey
# github https://github.com/runhey
import random
import re
from time import monotonic, sleep
from datetime import time, datetime, timedelta

from tasks.Component.GeneralBattle.general_battle import GeneralBattle
from tasks.Component.GeneralInvite.general_invite import GeneralInvite
from tasks.Component.GeneralBuff.general_buff import GeneralBuff
from tasks.Component.GeneralRoom.general_room import GeneralRoom
from tasks.Component.SwitchSoul.switch_soul import SwitchSoul
from tasks.GameUi.game_ui import GameUi
from tasks.GameUi.page import page_main, page_soul_zones, page_shikigami_records
from tasks.Orochi.assets import OrochiAssets
from tasks.Orochi.page import page_orochi
from tasks.Orochi.config import Orochi, UserStatus, Layer
from tasks.TrueOrochi.assets import TrueOrochiAssets
from module.atom.ocr import RuleOcr
from module.logger import logger
from module.base.timer import Timer
from module.exception import TaskEnd


# YYS-orochi-member-timeout: 队员模式等不到队长的最长等待。
# 原本这里没有任何上限，完全靠 device 的 300s 通用看门狗（stuck_record_add('BATTLE_STATUS_S')
# -> stuck_timer_long）打断；而那个看门狗抛的是 GameStuckError，会被 script.py 记成一次
# 「任务失败」，连败三次就是 Request human takeover -> exit(1)（进程没了没人拉起）。
# 实测 2026-11-24：号B（队员）12:29:51 开始等，队长那轮 11:00 就因为邀请失败结束了，
# 结果空跋 300s ×3（12:34:51 / 12:41:38 / 12:47:37）→ exit(1) → 停 8 小时 25 分。
# 「等不到队长」不是任务失败，而是一种常态（队长是另一个号，可能今天就没开队），
# 所以给它一个自己的短超时：90s 内没进房间就软跳过，15 分钟后再来看。
MEMBER_NO_LEADER_SECONDS = 90
MEMBER_RETRY_MINUTES = 15
# 同一台号每小时最多推一条「等不到队长」通知，别把手机刷爆
MEMBER_NOTIFY_INTERVAL = 3600


class ScriptTask(GeneralBattle, GeneralInvite, GeneralBuff, GeneralRoom, GameUi, SwitchSoul, OrochiAssets, TrueOrochiAssets):
    # YYS-orochi-member-timeout: 提成类属性，方便测试/临时调参（默认值见模块常量）
    MEMBER_NO_LEADER_SECONDS = MEMBER_NO_LEADER_SECONDS
    MEMBER_RETRY_MINUTES = MEMBER_RETRY_MINUTES
    MEMBER_NOTIFY_INTERVAL = MEMBER_NOTIFY_INTERVAL

    O_BATTLE_CLOCK = RuleOcr(
        roi=(1174, 52, 49, 26), area=(1174, 52, 49, 26),
        mode="Single", method="Default", keyword="", name="orochi_battle_clock",
    )

    def run(self) -> bool:
        # 御魂切换方式一
        if self.config.orochi.switch_soul.enable:
            self.goto_page(page_shikigami_records)
            self.run_switch_soul(self.config.orochi.switch_soul.switch_group_team)

        # 御魂切换方式二
        if self.config.orochi.switch_soul.enable_switch_by_name:
            self.goto_page(page_shikigami_records)
            self.run_switch_soul_by_name(self.config.orochi.switch_soul.group_name,
                                         self.config.orochi.switch_soul.team_name)
        # 根据选层切换御魂
        self.orochi_switch_soul()

        limit_count = self.config.orochi.orochi_config.limit_count
        limit_time = self.config.orochi.orochi_config.limit_time
        self.current_count = 0
        self.limit_count: int = limit_count
        self.limit_time: timedelta = timedelta(hours=limit_time.hour, minutes=limit_time.minute, seconds=limit_time.second)

        config: Orochi = self.config.orochi
        if not self.is_in_battle(True):
            if config.orochi_config.soul_buff_enable:
                self.goto_page(page_main)
                self.open_buff()
                self.soul(is_open=True)
                self.close_buff()

        success = True
        # YYS-orochi-member-timeout: 队员模式等不到队长时置 True，用于区分「真失败」
        self.orochi_no_leader = False
        match config.orochi_config.user_status:
            case UserStatus.LEADER: success = self.run_leader()
            case UserStatus.MEMBER: success = self.run_member()
            case UserStatus.ALONE: self.run_alone()
            case UserStatus.WILD: success = self.run_wild()
            case _: logger.error('Unknown user status')

        # 御魂结束后检测是否出现真蛇
        if config.orochi_config.check_true_orochi_enable:
            self.goto_page(page_orochi)
            self.screenshot()
            if self.appear(self.I_FIND_TS):
                logger.info('Find true orochi after orochi battle, set TrueOrochi task to run now')
                self.set_next_run(task='TrueOrochi', success=False, finish=False, server=False, target=datetime.now())
        # 记得关掉
        if config.orochi_config.soul_buff_enable:
            self.goto_page(page_main)
            self.open_buff()
            self.soul(is_open=False)
            self.close_buff()
        # 下一次运行时间
        # YYS-orochi-member-timeout: 先判软跳过 —— run_member 正常收尾时也返回 True，
        # 光看 success 分不出「打完达到上限」和「等不到队长就放弃」。
        if self.orochi_no_leader:
            # 等不到队长不是失败（不碰 failure_record，也不会连败三次把进程 exit(1)），
            # 15 分钟后再来看有没有人开队。
            # server=False 是关键：Orochi 的 server_update 是 11:00，不关的话
            # task_delay 会直接推到明天 11:00。
            self.set_next_run('Orochi', finish=True, success=True, server=False,
                              target=datetime.now() + timedelta(minutes=self.MEMBER_RETRY_MINUTES))
        elif success:
            self.set_next_run('Orochi', finish=True, success=True)
        else:
            self.set_next_run('Orochi', finish=False, success=False)

        raise TaskEnd

    def notify_no_leader(self):
        """
        YYS-orochi-member-timeout: 队员模式等不到队长的通知（限频）。

        这个状态可能持续一整天（队长号没开队 / 好友列表里找不到你），每 15 分钟推一条
        会把手机刷爆，所以同一台号每小时最多一条。节流状态挂在 self.device 上：
        Device 在同一个脚本进程里跨任务复用，而 task 模块每次 run 都会重新 load_module。
        """
        last = getattr(self.device, '_orochi_no_leader_notice_at', None)
        now = datetime.now()
        if last is not None and (now - last).total_seconds() < self.MEMBER_NOTIFY_INTERVAL:
            return
        self.device._orochi_no_leader_notice_at = now
        try:
            self.config.notifier.push(
                title='御魂-队员模式等不到队长',
                content=f'<{self.config.config_name}> 队员模式等了 {self.MEMBER_NO_LEADER_SECONDS} 秒没进房间，'
                        f'已跳过本轮（不计失败），{self.MEMBER_RETRY_MINUTES} 分钟后再试。'
                        f'请确认队长号那边正常开的。（每小时最多提醒一条）')
        except Exception as e:
            logger.warning(f'Push no-leader notification failed: {e}')

    def check_layer(self, layer: str) -> bool:
        """
        检查挑战的层数, 并选中挑战的层
        :return:
        """
        pos = self.list_find(self.L_LAYER_LIST, layer)
        if pos:
            self.device.click(x=pos[0], y=pos[1])
            return True

    def check_lock(self, lock: bool = True) -> bool:
        """
        检查是否锁定阵容, 要求在八岐大蛇界面
        :param lock:
        :return:
        """
        logger.info('Check lock: %s', lock)
        if lock:
            while 1:
                self.screenshot()
                if self.appear(self.I_OROCHI_LOCK):
                    return True
                if self.appear_then_click(self.I_OROCHI_UNLOCK, interval=1):
                    continue
        else:
            while 1:
                self.screenshot()
                if self.appear(self.I_OROCHI_UNLOCK):
                    return True
                if self.appear_then_click(self.I_OROCHI_LOCK, interval=1):
                    continue











    def run_leader(self):
        logger.info('Start run leader')
        self.goto_page(page_orochi)
        layer = self.config.orochi.orochi_config.layer
        self.check_layer(layer)
        # https://github.com/runhey/OnmyojiAutoScript/issues/592
        self.config.orochi.general_battle_config.lock_team_enable = True
        self.check_lock(self.config.orochi.general_battle_config.lock_team_enable)
        # 创建队伍
        logger.info('Create team')
        while 1:
            self.screenshot()
            if self.appear(self.I_CHECK_TEAM):
                break
            if self.appear_then_click(self.I_FORM_TEAM, interval=1):
                continue
        # 创建房间
        self.create_room()
        self.ensure_private()
        self.create_ensure()

        # 邀请队友
        success = True
        is_first = True
        # 这个时候我已经进入房间了哦
        while 1:
            self.screenshot()
            # 无论胜利与否, 都会出现是否邀请一次队友
            # 区别在于，失败的话不会出现那个勾选默认邀请的框
            if self.check_and_invite(self.config.orochi.invite_config.default_invite):
                continue

            # 检查猫咪奖励
            if self.appear_then_click(self.I_PET_PRESENT, action=self.C_WIN_3, interval=1):
                continue

            if self.current_count >= self.limit_count:
                if self.is_in_room():
                    logger.info('Orochi count limit out')
                    break

            if datetime.now() - self.start_time >= self.limit_time:
                if self.is_in_room():
                    logger.info('Orochi time limit out')
                    break



            # 如果没有进入房间那就不需要后面的邀请
            if not self.is_in_room():
                if self.is_room_dead():
                    logger.warning('Orochi task failed')
                    success = False
                    break
                continue

            # 点击挑战
            if not is_first:
                if self.run_invite(config=self.config.orochi.invite_config):
                    self.run_general_battle(config=self.config.orochi.general_battle_config)
                else:
                    # 邀请失败，退出任务
                    logger.warning('Invite failed and exit this orochi task')
                    success = False
                    break

            # 第一次会邀请队友
            if is_first:
                if not self.run_invite(config=self.config.orochi.invite_config, is_first=True):
                    logger.warning('Invite failed and exit this orochi task')
                    success = False
                    break
                else:
                    is_first = False
                    self.run_general_battle(config=self.config.orochi.general_battle_config)

        # 当结束或者是失败退出循环的时候只有两个UI的可能，在房间或者是在组队界面
        # 如果在房间就退出
        if self.exit_room():
            pass
        # 如果在组队界面就退出
        if self.exit_team():
            pass

        self.goto_page(page_main)

        if not success:
            return False
        return True

    def run_member(self):
        logger.info('Start run member')
        # self.ui_goto(page_soul_zones)
        # self.check_lock(self.config.orochi.general_battle_config.lock_team_enable)

        # 进入战斗流程
        self.device.stuck_record_add('BATTLE_STATUS_S')
        # YYS-orochi-member-timeout: 只在「干等」时计时：一旦进了房间/进了战斗就重置，
        # 所以不会误伤正常的长时间挂机打本
        no_leader_timer = Timer(self.MEMBER_NO_LEADER_SECONDS).start()
        while 1:
            self.screenshot()

            # 检查猫咪奖励
            if self.appear_then_click(self.I_PET_PRESENT, action=self.C_WIN_3, interval=1):
                continue

            if self.current_count >= self.limit_count:
                logger.info('Orochi count limit out')
                break
            if datetime.now() - self.start_time >= self.limit_time:
                logger.info('Orochi time limit out')
                break

            if self.check_then_accept():
                no_leader_timer.reset()
                continue

            if self.is_in_room():
                self.device.stuck_record_clear()
                no_leader_timer.reset()
                if self.wait_battle(wait_time=self.config.orochi.invite_config.wait_time):
                    self.run_general_battle(config=self.config.orochi.general_battle_config)
                else:
                    break
            # 队长秒开的时候，检测是否进入到战斗中
            elif self.check_take_over_battle(False, config=self.config.orochi.general_battle_config):
                no_leader_timer.reset()
                continue
            elif no_leader_timer.reached():
                # 等不到队长：软跳过（不计失败），把 stuck record 清掉，避免 300s 看门狗继续算账
                logger.warning(f'No team leader within {self.MEMBER_NO_LEADER_SECONDS}s, '
                               f'give up this round and retry in {MEMBER_RETRY_MINUTES}min')
                self.device.stuck_record_clear()
                self.orochi_no_leader = True
                self.notify_no_leader()
                break

        while 1:
            # 有一种情况是本来要退出的，但是队长邀请了进入的战斗的加载界面
            if self.appear(self.I_CHECK_MAIN) or self.appear(self.I_CHECK_EXPLORATION):
                break
            # 如果可能在房间就退出
            if self.exit_room():
                pass
            # 如果还在战斗中，就退出战斗
            if self.exit_battle():
                pass


        self.goto_page(page_main)
        return True

    def run_alone(self):
        logger.info('Start run alone')
        self.goto_page(page_orochi)
        layer = self.config.orochi.orochi_config.layer
        self.check_layer(layer)
        self.check_lock(self.config.orochi.general_battle_config.lock_team_enable)

        def is_in_orochi(screenshot=False) -> bool:
            if screenshot:
                self.screenshot()
            return self.appear(self.I_OROCHI_FIRE)

        while 1:
            self.screenshot()

            # 检查猫咪奖励
            if self.appear_then_click(self.I_PET_PRESENT, action=self.C_WIN_3, interval=1):
                continue

            if not is_in_orochi():
                continue

            if self.current_count >= self.limit_count:
                logger.info('Orochi count limit out')
                break
            if datetime.now() - self.start_time >= self.limit_time:
                logger.info('Orochi time limit out')
                break

            # 点击挑战
            while 1:
                self.screenshot()
                if self.appear_then_click(self.I_OROCHI_FIRE, interval=1):
                    pass

                if not self.appear(self.I_OROCHI_FIRE):
                    self.run_general_battle(config=self.config.orochi.general_battle_config)
                    break

        # 回去
        while 1:
            self.screenshot()
            if not self.appear(self.I_FORM_TEAM):
                break
            if self.appear_then_click(self.I_UI_BACK_YELLOW, interval=1):
                continue

        self.goto_page(page_main)

    def run_wild(self):
        logger.info('Start run wild')

        # 已经在战斗中不必初始化，保证已经组队开始战斗的情况下可以自动执行后续任务
        if not self.is_in_battle(True):
            self.goto_page(page_orochi)
            layer = self.config.orochi.orochi_config.layer
            self.check_layer(layer)
            self.check_lock(self.config.orochi.general_battle_config.lock_team_enable)
            # 创建队伍
            logger.info('Create team')
            while 1:
                self.screenshot()
                if self.appear(self.I_CHECK_TEAM):
                    break
                if self.appear_then_click(self.I_FORM_TEAM, interval=1):
                    continue
            # 创建房间
            self.create_room()
            self.ensure_public()
            self.create_ensure()

        success = True
        while 1:
            self.screenshot()
            # 无论胜利与否, 都会出现是否邀请一次队友
            # 区别在于，失败的话不会出现那个勾选默认邀请的框
            if self.check_and_invite(self.config.orochi.invite_config.default_invite):
                continue

            # 检查猫咪奖励
            if self.appear_then_click(self.I_PET_PRESENT, action=self.C_WIN_3, interval=1):
                continue

            if self.current_count >= self.limit_count:
                if self.is_in_room():
                    logger.info('Orochi count limit out')
                    break

            if datetime.now() - self.start_time >= self.limit_time:
                if self.is_in_room():
                    logger.info('Orochi time limit out')
                    break

            if not self.is_in_room():
                if self.is_room_dead():
                    logger.warning('Orochi task failed')
                    success = False
                    break
                continue

            # 点击挑战
            logger.info('Wait for starting')
            while 1:
                self.screenshot()
                # 在进入战斗前必然会出现挑战界面，因此点击失败必须重复点击，防止卡在挑战界面，
                # 点击成功后如果网络卡顿，导致没有进入战斗，则无法进入 run_general_battle 流程，
                # 所以如果判断是在战斗中，则执行通用战斗流程
                if not self.is_in_battle(False):
                    if not self.is_in_room() and self.is_room_dead():
                        break
                    if not self.appear_then_click(self.I_OROCHI_WILD_FIRE, interval=1, threshold=0.8):
                        continue

                self.screenshot()
                if not self.appear(self.I_OROCHI_WILD_FIRE, threshold=0.8):
                    self.run_general_battle(config=self.config.orochi.general_battle_config)
                    break

        # 当结束或者是失败退出循环的时候只有两个UI的可能，在房间或者是在组队界面
        # 如果在房间就退出
        if self.exit_room():
            pass
        # 如果在组队界面就退出
        if self.exit_team():
            pass

        self.goto_page(page_main)

        if not success:
            return False
        return True

    def is_room_dead(self) -> bool:
        # 如果在探索界面或者是出现在组队界面，那就是可能房间死了
        sleep(0.5)
        if self.appear(self.I_MATCHING) or self.appear(self.I_CHECK_EXPLORATION):
            sleep(0.5)
            if self.appear(self.I_MATCHING) or self.appear(self.I_CHECK_EXPLORATION):
                return True
        return False

    def battle_wait(self, random_click_swipt_enable: bool) -> bool:
        """
        重写战斗等待
        # https://github.com/runhey/OnmyojiAutoScript/issues/95
        :param random_click_swipt_enable:
        :return:
        """
        # 重写
        self.device.stuck_record_add('BATTLE_STATUS_S')
        self.device.click_record_clear()
        self.C_REWARD_1.name = 'C_REWARD'
        self.C_REWARD_2.name = 'C_REWARD'
        self.C_REWARD_3.name = 'C_REWARD'
        # 战斗过程 随机点击和滑动 防封
        logger.info("Start battle process")
        next_clock_check = 0.0
        previous_battle_seconds = None
        while 1:
            self.screenshot()
            # 用战斗内倒计时刷新卡死计时器（上游），战斗真的卡住时倒计时不动，仍然会超时。
            now = monotonic()
            if now >= next_clock_check:
                next_clock_check = now + 10
                clock = self.O_BATTLE_CLOCK.ocr(self.device.image) or ""
                match = re.fullmatch(r"([0-9]{1,2}):([0-5][0-9])", clock.replace("：", ":").replace(" ", ""))
                if match:
                    minutes, seconds = map(int, match.groups())
                    battle_seconds = minutes * 60 + seconds
                    # Refresh only on plausible forward movement so a frozen screen still times out.
                    if previous_battle_seconds is not None and 0 < battle_seconds - previous_battle_seconds <= 35:
                        self.device.stuck_timer.reset()
                        self.device.stuck_timer_long.reset()
                    previous_battle_seconds = battle_seconds
            # YYS-soul-drop-event-patch: 「时运加成」活动弹窗（11-28 00:00 ~ 11-29 23:59）
            # 盖在奖励页上，只有右上角 X 能关；不关的话下面的 C_REWARD 随机点永远
            # 打在弹窗上（三个 ROI 都躲开 X），9 次后 GameTooManyClickError。
            if self.appear_then_click(self.I_EVENT_SOUL_CLOSE, interval=1.0):
                continue
            action_click = random.choice([self.C_WIN_1, self.C_WIN_2, self.C_WIN_3])
            if self.appear_then_click(self.I_WIN, action=action_click ,interval=0.8):
                # 赢的那个鼓
                continue
            if self.appear(self.I_GREED_GHOST):
                # 贪吃鬼
                logger.info('Win battle')
                self.wait_until_appear(self.I_REWARD, wait_time=1.5)
                self.screenshot()
                if not self.appear(self.I_GREED_GHOST):
                    logger.warning('Greedy ghost disappear. Maybe it is a false battle')
                    continue
                while 1:
                    self.screenshot()
                    # YYS-soul-drop-event-patch: 先关「时运加成」弹窗再点奖励
                    if self.appear_then_click(self.I_EVENT_SOUL_CLOSE, interval=1.0):
                        continue
                    # 处理御魂溢出
                    if self.appear_then_click(self.I_OVER_GHOST):
                        continue

                    action_click = random.choice([self.C_REWARD_1, self.C_REWARD_2, self.C_REWARD_3])
                    if not self.appear(self.I_GREED_GHOST):
                        break
                    if self.click(action_click, interval=1.5):
                        continue
                return True
            if self.appear(self.I_REWARD):
                # 魂
                logger.info('Win battle')
                appear_greed_ghost = self.appear(self.I_GREED_GHOST)
                while 1:
                    self.screenshot()
                    # YYS-soul-drop-event-patch: 先关「时运加成」弹窗再点奖励
                    if self.appear_then_click(self.I_EVENT_SOUL_CLOSE, interval=1.0):
                        continue
                    # 处理御魂溢出
                    if self.appear_then_click(self.I_OVER_GHOST):
                        continue

                    action_click = random.choice([self.C_REWARD_1, self.C_REWARD_2, self.C_REWARD_3])
                    if self.appear_then_click(self.I_REWARD, action=action_click, interval=1.5):
                        continue
                    if not self.appear(self.I_REWARD):
                        break
                return True

            if self.appear(self.I_FALSE):
                logger.warning('False battle')
                self.ui_click_until_disappear(self.I_FALSE)
                return False

            # 如果开启战斗过程随机滑动
            if random_click_swipt_enable:
                self.random_click_swipt()

    def orochi_switch_soul(self) -> None:
        # 判断是否开启根据选层切换御魂
        orochi_switch_soul = self.config.orochi.switch_soul
        if not orochi_switch_soul.auto_switch_soul:
            return

        group_team: str = None
        layer = self.config.orochi.orochi_config.layer
        match layer:
            case Layer.TEN:
                group_team = orochi_switch_soul.ten_switch
            case Layer.ELEVEN:
                group_team = orochi_switch_soul.eleven_switch
            case Layer.TWELVE:
                group_team = orochi_switch_soul.twelve_switch
            case Layer.THIRTEEN:
                group_team = orochi_switch_soul.thirteen_switch

        if orochi_switch_soul.auto_switch_soul:
            self.goto_page(page_shikigami_records)
            self.run_switch_soul(group_team)


if __name__ == '__main__':
    from module.config.config import Config
    from module.device.device import Device
    c = Config('oas1')
    d = Device(c)
    t = ScriptTask(c, d)

    t.run()








