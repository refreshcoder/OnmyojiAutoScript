# This Python file uses the following encoding: utf-8
# @author runhey
# github https://github.com/runhey
from cached_property import cached_property
from datetime import datetime, timedelta
from time import sleep


from module.base.timer import Timer
from module.logger import logger
from module.exception import TaskEnd


from tasks.Component.RightActivity.right_activity import RightActivity
from tasks.Component.GeneralBattle.general_battle import GeneralBattle
from tasks.Component.GeneralBattle.battle import Battle
from tasks.Component.GeneralBattle.battle_wait import (
    BattleResult, HookSignal, PerTaskPreset, PrivateContext, PublicContext,
    battle_wait_strategy, battle_wait_options, runtime,
)
from tasks.Component.GeneralBattle.config_general_battle import GeneralBattleConfig
from tasks.Component.GeneralInvite.general_invite import GeneralInvite
from tasks.Component.SwitchSoul.switch_soul import SwitchSoul
from tasks.GameUi.game_ui import GameUi
from tasks.GameUi.page import page_main, page_shikigami_records
from tasks.MetaDemon.config import MetaDemon, DefaultStrategy, Strategy
from tasks.MetaDemon.assets import MetaDemonAssets
from tasks.MetaDemon.state import MetaDemonState
from tasks.Restart.assets import RestartAssets
from tasks.ActivityShikigami.assets import ActivityShikigamiAssets



class Star56(GameUi, MetaDemonAssets):

    # YYS-md-star-multi: 逐星多选用的星级集合
    ALL_STARS = {1, 2, 3, 4, 5, 6}
    LOW_STARS = {1, 2, 3, 4}
    HIGH_STARS = {5, 6}

    @cached_property
    def cached_strategies(self) -> dict[str, list[int]]:
        return Strategy.parse_all(self.config.meta_demon.md_strategies)

    @cached_property
    def cached_default_group_team(self) -> list[int]:
        return Strategy.parse_group_team(self.config.meta_demon.md_default_strategy.md_preset_group_team_default_1) \
            + Strategy.parse_group_team(self.config.meta_demon.md_default_strategy.md_preset_group_team_default_2)

    def is_star56(self):
        if not self.appear(self.I_STAR56_POS_1):
            return True
        return False

    def hp_threshold_low(self, image):
        """
        @param image:
        @return: 血量小于阈值返回True
        """
        return self.appear(self.I_STAR56_HP_THRESHOLD_F) and not self.appear(self.I_STAR56_HP_THRESHOLD_T)

    @classmethod
    def strategy2group_team(cls, strategies: dict[str, list[int]], detect_name: str) -> list[int] | None:
        """
        先是默认的完全匹配，然后是1个字符不同，最后是2个字符不同
        @param strategies:
        @param detect_name:
        @return:
        """
        for i in range(2):
            for key_name in strategies:
                if len(key_name) != len(detect_name):
                    continue
                diff_count = sum(1 for c1, c2 in zip(key_name, detect_name) if c1 != c2)
                if diff_count <= i < len(detect_name):
                    return strategies[key_name]
        return None

    def get_group_team(self, detect_name: str) -> list[int]:
        tmp = self.strategy2group_team(self.cached_strategies, detect_name)
        return tmp if tmp else self.cached_default_group_team

    # YYS-md-star14 part3
    # ------------------------------------------------------------------------------------------------------------------
    # YYS-md-star14 / YYS-md-star-multi：用「裂变之眼召唤队列」按星级挑之眼再召唤。
    # 队列面板里每档之眼一张卡、按星级升序排列（实机 5 档：2/3/4/5/6 星）。
    # 早期靠图标底色分档（2 星=灰底单叶 I_EYE_2STAR，3/4 星=紫底双叶 I_EYE_LOW，
    # 5/6 星=红底三叶），分不开同档内的两星；现在改成数卡底部的 6 格星点（见 detect_eye_cards），
    # 可以精确到单星，配合 md_share.share_star_1..6 六个复选框就能任意组合。
    # 实机验证基准：cards_marked.png 的 4 张卡（真值 3/4/5/6）全部数对。
    # ------------------------------------------------------------------------------------------------------------------
    def open_eye_queue(self) -> bool:
        """点「全部队列」左边的裂变之眼图标，打开「裂变之眼召唤队列」面板"""
        timer = Timer(8).start()
        while 1:
            self.screenshot()
            if self.appear(self.I_QUEUE_SUMMON):
                return True
            if timer.reached():
                logger.warning('Eye queue panel not open')
                return False
            if self.click(self.C_EYE_QUEUE, interval=1.5):
                continue

    def close_eye_queue(self):
        self.click(self.C_QUEUE_CLOSE, interval=1)
        sleep(0.5)

    # YYS-md-star-multi: 队列里逐星识别之眼。
    # 每张之眼卡底部都有一排 6 格星点，点亮数 = 星级（实机帧 cards_marked.png：
    # 3/4/5/6 星卡分别亮 3/4/5/6 格）。直接数亮橙点比按图标底色分档（灰单叶=2、
    # 紫双叶=3-4、红三叶=5-6）更细，而且不用给每个星级配模板。
    EYE_PANEL_X = (380, 940)      # 星点行所在的 x 范围（队列面板卡片区）
    EYE_PIP_Y = (362, 392)        # 星点行 y 范围，实测 ±6px 抖动不影响结果
    EYE_PIP_MIN_RUN = 5           # 一个点亮星点宽 6~8px；卡框金边只有 4px，用它排除
    EYE_PIP_COL_GAP = 25          # 相邻两点 <=25px 归同一张卡（实测卡内间隔 3~5，卡间 74）
    EYE_PIP_SLOT = 9              # 星点间距，用于从点行起点算卡片中心

    # YYS-md-boss-star: 「自己发现」槽位的星点行（与队列之眼同一套点阵，但更靠近、需按槽采样）。
    # 实机量出：头像框 x 30..103 / y 133..218，星点带 y 202..220，6 槽 pitch=11、宽 9。
    BOSS_PIP_Y = (202, 220)
    BOSS_PIP_X0 = 29
    BOSS_PIP_PITCH = 11
    BOSS_PIP_WIDTH = 9
    BOSS_PIP_LIT_MIN = 0.15    # 判定为点亮所需的亮核占比
    BOSS_PIP_DARK_MAX = 0.10   # 判定为未点亮允许的最大占比
    BOSS_PIP_GAP_MIN = 0.06    # 两簇必须分得开，否则视为读不出来

    def read_own_boss_star(self, image) -> int:
        """
        数「自己发现」槽位的星点，得到上次运行留下的那只鬼王的精确星级。
        只对自己发现槽位有效：好友发现区整块被压暗，实测采不到有效信号。
        @return: 1..6 星级；0 = 读不出来（空槽 / 双峰自检不过），调用方退回 is_star56 粗判。
        """
        y0, y1 = self.BOSS_PIP_Y
        ratios = []
        for i in range(6):
            x0 = self.BOSS_PIP_X0 + i * self.BOSS_PIP_PITCH
            patch = image[y0:y1, x0:x0 + self.BOSS_PIP_WIDTH].astype(int).reshape(-1, 3)
            r, g, b = patch[:, 0], patch[:, 1], patch[:, 2]
            ratios.append(float(((r > 200) & (g > 120) & (b < 140)).mean()))
        lit = sorted(v for v in ratios if v >= self.BOSS_PIP_LIT_MIN)
        dark = sorted(v for v in ratios if v < self.BOSS_PIP_LIT_MIN)
        if not lit:
            return 0
        if dark and (dark[-1] > self.BOSS_PIP_DARK_MAX
                     or lit[0] - dark[-1] < self.BOSS_PIP_GAP_MIN):
            # 分不开 = 没把握，宁可退回粗判
            logger.debug(f'Boss star pips not separable: {[round(v, 2) for v in ratios]}')
            return 0
        star = len(lit)
        logger.info(f'Boss star read from pips: {star} ({[round(v, 2) for v in ratios]})')
        return star

    def detect_eye_cards(self, image) -> list[tuple[int, int, int]]:
        """
        数星点，识别队列面板里每张之眼卡的星级。
        @return: [(星级, 点击x, 点击y), ...]，按星级升序；识别不到返回 []
        """
        x0, x1 = self.EYE_PANEL_X
        y0, y1 = self.EYE_PIP_Y
        band = image[y0:y1, x0:x1].astype(int)
        r, g, b = band[:, :, 0], band[:, :, 1], band[:, :, 2]
        # 点亮=亮橙(r高 g中 b低)；紫底(120,100,130)、红底(150,45,45)、未点亮的灰点(r≈g≈b) 全部排除
        lit = (r > 195) & (g > 110) & (b < 140)
        col = lit.sum(axis=0)

        runs = []
        i = 0
        while i < len(col):
            if col[i] < 3:
                i += 1
                continue
            j = i
            while j + 1 < len(col) and col[j + 1] >= 3:
                j += 1
            if j - i + 1 >= self.EYE_PIP_MIN_RUN:
                runs.append((x0 + i, x0 + j))
            i = j + 1

        cards = []
        for a, e in runs:
            if cards and a - cards[-1][1] <= self.EYE_PIP_COL_GAP:
                cards[-1] = (cards[-1][0], e, cards[-1][2] + 1)
            else:
                cards.append((a, e, 1))

        out = [(n, a + self.EYE_PIP_SLOT * 3, (y0 + y1) // 2 - 40)
               for a, e, n in cards if 1 <= n <= 6]
        out.sort()
        return out

    def summon_by_eye_queue(self, stars: set[int]) -> tuple[bool, int]:
        """
        打开召唤队列 → 在已选星级里挑最低的一档之眼 → 点立即召唤 → 等鬼王详情页
        @param stars: 允许召唤（并分享）的星级集合
        @return: (是否成功, 实际用的星级)；失败时星级为 0，调用方别再盲点召唤
        """
        if not self.open_eye_queue():
            return False, 0

        self.screenshot()
        cards = self.detect_eye_cards(self.device.image)
        if not cards:
            logger.warning('Eye queue: no eye card detected by star pips')
            self.close_eye_queue()
            return False, 0
        logger.info(f'Eye queue cards: {[(s, x, y) for s, x, y in cards]}')

        candidates = [c for c in cards if c[0] in stars]
        if not candidates:
            logger.warning(f'Eye queue: no card in selected stars {sorted(stars)}')
            self.close_eye_queue()
            return False, 0

        star, cx, cy = min(candidates, key=lambda c: (c[0], c[1]))
        logger.info(f'Select {star}-star eye at ({cx}, {cy})')
        self.device.click(cx, cy)
        sleep(0.6)

        self.screenshot()
        if not self.appear(self.I_QUEUE_SUMMON):
            logger.warning('Eye queue panel closed unexpectedly')
            return False, 0
        self.appear_then_click(self.I_QUEUE_SUMMON, interval=1)

        timer = Timer(20).start()
        while 1:
            sleep(1)
            self.screenshot()
            if self.appear(self.I_BATTLE_DEMON):
                logger.info(f'Demon summoned by {star}-star eye')
                return True, star
            if timer.reached():
                logger.warning('Summon by eye queue timeout')
                self.close_eye_queue()
                return False, 0


class ScriptTask(RightActivity, Battle, GeneralBattle, GeneralInvite, SwitchSoul, Star56):

    def run(self):
        # 注：每日上限预检在下方进入活动前，见 meta_demon_config.max_demons / md_share.max_runs
        if self.config.meta_demon.switch_soul.enable:
            self.goto_page(page_shikigami_records)
            self.run_switch_soul(self.config.meta_demon.switch_soul.switch_group_team)

        if self.config.meta_demon.switch_soul.enable_switch_by_name:
            self.goto_page(page_shikigami_records)
            self.run_switch_soul_by_name(self.config.meta_demon.switch_soul.group_name,
                                         self.config.meta_demon.switch_soul.team_name)

        md_conf = self.config.meta_demon.meta_demon_config
        share_config = self.config.meta_demon.md_share
        only_summon_and_share = md_conf.only_summon_and_share

        # 每日上限预检：达到上限就不进活动，等到次日服务器刷新
        if only_summon_and_share:
            if share_config.max_runs and self.md_state.share_runs >= share_config.max_runs:
                logger.info(f'Share runs limit reached ({self.md_state.share_runs}/{share_config.max_runs}), '
                            f'skip MetaDemon until server reset')
                self.set_next_run(task="MetaDemon", success=True, server=False,
                                  target=self.next_server_reset())
                raise TaskEnd
        elif md_conf.max_demons and self.md_state.demons_killed >= md_conf.max_demons:
            logger.info(f'Daily demon limit reached ({self.md_state.demons_killed}/{md_conf.max_demons}), '
                        f'skip MetaDemon until server reset')
            self.set_next_run(task="MetaDemon", success=True, server=False,
                              target=self.next_server_reset())
            raise TaskEnd

        if not self.enter_meta_demon():
            # YYS-md-entry: 进不了活动就安静地按检查间隔重排，别把整个客户端重启一遍
            logger.warning('Cannot reach MetaDemon panel from courtyard, skip this run')
            self.config.notifier.push(content='庭院右侧活动栏里找不到超鬼王入口，本次跳过', title='超鬼王')
            target = datetime.now() + timedelta(minutes=md_conf.shared_check_interval)
            self.set_next_run(task="MetaDemon", success=True, server=False, target=target)
            raise TaskEnd

        if self.config.meta_demon.meta_demon_config.meta_crafting_card:
            self.crafting()

        if share_config.enable and not only_summon_and_share:
            logger.warning('Share is enabled but only_summon_and_share is off; '
                           'sharing is only available in summon & share only mode')

        # 只召唤并分享鬼王，不自己战斗
        if only_summon_and_share:
            success = self.run_summon_and_share()
            if success:
                self.md_state.incr_share_runs()
            self.exit_meta_demon()
            logger.info('Exit MetaDemon (summon & share only)')
            limit = share_config.max_runs
            if limit and self.md_state.share_runs >= limit:
                # 达到最长运行次数：不再每 X 分钟分享，休息到次日服务器刷新
                logger.info(f'Share runs reached daily limit ({self.md_state.share_runs}/{limit}), '
                            f'stop interval sharing until server reset')
                self.config.notifier.push(
                    content=f'今日鬼王分享已达上限 ({self.md_state.share_runs}/{limit})，休息到服务器刷新',
                    title='超鬼王')
                target = self.next_server_reset()
            else:
                # 这次只处理一只鬼王，鬼王被好友击杀后再由调度器重新召唤
                delay = share_config.interval if success else max(share_config.interval, 30)
                target = datetime.now() + timedelta(minutes=delay)
            self.set_next_run(task="MetaDemon", success=success, server=False, target=target)
            raise TaskEnd

        boss_timer = Timer(50)
        boss_timer.start()
        first_battle_for_easy_boss = True
        # YYS-md-star-battle: 打手星级多选（只限制自己的鬼王，好友分享的照旧）
        max_demons = md_conf.max_demons
        self_boss_skip = False  # 自己召唤出不勾的星级时不挑战
        eye_exhausted = False  # YYS-md-star14 part3: 1-4 星之眼用完，本次不再召唤
        fought_slot = None  # 本次点击进入战斗的鬼王槽位: self/other1/other2
        demon_limit_reached = False  # 是否达到每日打鬼王上限
        re_enter_failed = 0  # YYS-md-entry: 从庭院回不去面板的连续次数
        pause_exhaustion = md_conf.pause_exhaustion  # 疲劳暂停阈值（0=不启用）
        pause_notified = False  # 每次运行只提醒一次，避免每轮刷屏
        while 1:
            battle_processing = False
            is_hard_boss = False  # 五星或者六星
            fought_slot = None
            self.screenshot()
            if not self.on_demon_panel():
                # 意外退出了活动页（如返回键点多了）：从庭院重新进入
                if self.appear(self.I_CHECK_MAIN):
                    logger.warning('Left MetaDemon panel unexpectedly, re-enter activity')
                    if self.enter_meta_demon():
                        re_enter_failed = 0
                    else:
                        re_enter_failed += 1
                        if re_enter_failed >= 2:
                            logger.warning('Cannot re-enter MetaDemon panel, end this run')
                            break
                continue

            # 疲劳达到阈值时优先召唤鬼王（开关控制，判定先于原有逻辑）
            if self.config.meta_demon.meta_demon_config.md_fatigue_summon_first:
                fatigue = self.current_exhaustion()
                if 61 <= fatigue <= 100 and self.appear(self.I_BOSS_EMPTY):
                    logger.info('Fatigue >= 61, summon demon first')
                    if self.find_demon():
                        boss_timer.reset()
                        continue

            # 先看自己有没有鬼王要打
            has_self_boss = (not self.appear(self.I_BOSS_EMPTY) and
                             (self.appear(self.I_BOSS_CONVENE) or self.appear(self.I_BOOS_PUBLIC)))
            if has_self_boss and not self.own_boss_star_ok():
                # YYS-md-star-battle: 星级不在勾选项里，留在槽位里等它过期
                if not self_boss_skip:
                    logger.info('Own boss star not selected, skip it')
                    self.config.notifier.push(content='自己召唤的鬼王星级不在「打手星级」勾选里，已跳过',
                                              title='超鬼王')
                    self_boss_skip = True
            elif has_self_boss:
                logger.info('Try to battle boss from self')
                self.click(self.I_BOSS_EMPTY, interval=1.5)
                battle_processing = True
                fought_slot = 'self'
                if self.is_star56():
                    is_hard_boss = True
            # 看别人的是否给我共享鬼王
            if not battle_processing and self.config.meta_demon.meta_demon_config.auto_shared_boss:
                if not self.appear(self.I_BOSS_EMPTY_1) and self.ocr_appear(self.O_BOSS_EMPTY_1):
                    logger.info('Try to battle boss 1 from others')
                    self.click(self.I_BOSS_EMPTY_1, interval=1.5)
                    if self.ui_click(self.I_BOSS_EMPTY_1, stop=self.I_BATTLE_DEMON, interval=1.5, timeout=10):
                        battle_processing = True
                        fought_slot = 'other1'
                        is_hard_boss = True
                    else:
                        # 详情页没打开（如刚打完还在结算动画）：回面板，本轮稍后再试，
                        # 不能无限重点同一个槽位（会触发 GameTooManyClickError）
                        logger.warning('Open shared boss 1 detail failed, back to panel')
                        self.back_to_demon_panel()
                elif not self.appear(self.I_BOSS_EMPTY_2):
                    logger.info('Try to battle boss 2 from others')
                    self.click(self.I_BOSS_EMPTY_2, interval=1.5)
                    # 注意：这里必须点槽位2自己；旧代码误写成 I_BOSS_EMPTY_1，
                    # 槽位2打不开时会去反复点槽位1（可能是“击败奖励”位）触发 TooManyClick
                    if self.ui_click(self.I_BOSS_EMPTY_2, stop=self.I_BATTLE_DEMON, interval=1.5, timeout=10):
                        battle_processing = True
                        fought_slot = 'other2'
                        is_hard_boss = True
                    else:
                        logger.warning('Open shared boss 2 detail failed, back to panel')
                        self.back_to_demon_panel()
            # 是否喝茶 疲劳满了就不打了
            current_exhaustion = self.current_exhaustion()
            # 疲劳暂停阈值：到值即停（不等满100），推送提醒手动打6星降疲劳，恢复后自动继续
            if pause_exhaustion and current_exhaustion >= pause_exhaustion:
                if not pause_notified:
                    logger.info(f'Exhaustion {current_exhaustion} reached pause threshold {pause_exhaustion}')
                    self.config.notifier.push(
                        content=f'超鬼王疲劳度已到 {current_exhaustion}（阈值 {pause_exhaustion}），战斗已暂停。\n'
                                '请手动打一次6星鬼王降疲劳，或等自然恢复；脚本每1分钟检查，恢复后自动继续',
                        title='超鬼王')
                    pause_notified = True
                if not self.wait_exhaustion_below(pause_exhaustion):
                    logger.warning('Wait for exhaustion below pause threshold timed out, exit')
                    break
                boss_timer.reset()
                logger.info('Exhaustion back under pause threshold, resume battling')
                current_exhaustion = self.current_exhaustion()  # 刷新，避免拿暂停前旧值误入满疲劳分支
            if current_exhaustion > 100:
                if self.config.meta_demon.meta_demon_config.auto_tea:
                    logger.info('Exhaustion is full, buy tea')
                    boss_timer.reset()
                    self.buy_tea()
                elif battle_processing:
                    # 疲劳满了但已有鬼王要打：等疲劳恢复到可打，接着打
                    logger.info('Exhaustion is full but a demon is ready, waiting for recovery ...')
                    if not self.wait_exhaustion_recover():
                        logger.warning('Wait for exhaustion recovery timed out, exit')
                        break
                    boss_timer.reset()
                else:
                    # 没有鬼王要打且疲劳已满：退出，按设定的间隔再来检查
                    logger.info('Exhaustion is full and nothing to fight, exit for interval re-check')
                    break
            # 超时结束
            if boss_timer.reached():
                logger.info('Time out, exit')
                break
            # 5/6星特殊处理 + 使用自定义策略组
            target_group_team = [None, None]
            if is_hard_boss:
                logger.info('Hard boss')
                if self.config.meta_demon.meta_demon_config.md_use_strategy:
                    detect_full_name = self.O_MD_FULL_NAME.ocr_single(self.device.image)
                    logger.info(f'detect_full_name: {detect_full_name}')
                    if not detect_full_name:
                        detect_full_name = ''
                    group_team = self.get_group_team(detect_full_name)
                    if self.hp_threshold_low(self.device.image):
                        logger.info('Hp threshold low')
                        target_group_team = group_team[2:4]
                    else:
                        logger.info('Hp threshold high')
                        target_group_team = group_team[0:2]
            else:
                if self.config.meta_demon.meta_demon_config.md_use_strategy and first_battle_for_easy_boss:
                    logger.info('Normal boss first battle use default group team')
                    target_group_team = self.cached_default_group_team
            if battle_processing and self.appear(self.I_BATTLE_DEMON):
                logger.info(f'preset group team: {target_group_team}')
                # YYS-md-damage-boost: 5/6 星挑战前把「2.5倍伤害」扳到配置要求的状态
                if is_hard_boss:
                    self.ensure_damage_boost(md_conf.high_star_damage_boost)
                self.battle_boss(target_group_team[0], target_group_team[1])
                if first_battle_for_easy_boss:
                    first_battle_for_easy_boss = False
                if is_hard_boss:
                    first_battle_for_easy_boss = True
                boss_timer.reset()
                # 每日打掉计数：刚打的槽位变空说明这只鬼王已被打掉
                if self.count_killed_demon(fought_slot):
                    if max_demons and self.md_state.demons_killed >= max_demons:
                        logger.info(f'Demons killed today reached limit '
                                    f'({self.md_state.demons_killed}/{max_demons}), exit')
                        demon_limit_reached = True
                        break
                continue

            # 自己召唤鬼王（跳过的高星鬼王还占着槽位，不再召唤）
            if current_exhaustion < 90 and not self_boss_skip and not eye_exhausted:
                if self.find_demon():
                    boss_timer.reset()
                    continue
                # YYS-md-star14 part3: 没有 1-4 星之眼，本次不再召唤，继续处理好友的鬼王
                logger.info('No 1-4 star eye left, stop summoning in this run')
                eye_exhausted = True

        # 退出
        self.ui_click(self.I_UI_BACK_YELLOW, self.I_CHECK_MAIN, interval=1.4)
        logger.info('Exit MetaDemon')
        if demon_limit_reached:
            self.config.notifier.push(
                content=f'今日打掉鬼王已达上限 ({self.md_state.demons_killed}/{max_demons})，休息到服务器刷新',
                title='超鬼王')
            target = self.next_server_reset()
        else:
            # 没有鬼王可打（或疲劳满且无鬼王）：每 X 分钟再来检查是否被分享了鬼王
            target = datetime.now() + timedelta(minutes=md_conf.shared_check_interval)
        self.set_next_run(task="MetaDemon", success=True, server=False, target=target)
        raise TaskEnd

    # ------------------------------------------------------------------------------------------------------------------
    # 面板定位 / 活动重进
    # ------------------------------------------------------------------------------------------------------------------
    def active_star_plan(self) -> tuple[bool, set[int]]:
        """
        YYS-md-star-multi / YYS-md-star-battle: 本次召唤要不要走「裂变之眼召唤队列」、
        以及在队列里允许挑哪些星级。

        上供侧和打手侧各自一套星级勾选，互不干扰：
          - 只召唤并分享（且分享已开启）-> md_share.share_star_1..6
          - 其余（打手/自己打）        -> meta_demon_config.battle_star_1..6
        直接点「寻找鬼王」会按默认之眼召唤（实测从 3 星起），星级不可控，
        所以只要星级被限定（没勾满 6 档）就必须走队列（数星点选卡）。
        """
        md_conf = self.config.meta_demon.meta_demon_config
        con = self.config.meta_demon.md_share
        if md_conf.only_summon_and_share and con.enable:
            stars = con.stars          # 上供侧
        else:
            stars = md_conf.battle_stars   # 打手侧
        return stars != self.ALL_STARS, stars

    def own_boss_star_ok(self) -> bool:
        """
        YYS-md-star-battle: 自己槽位里那只鬼王要不要打。
        - 刚通过队列召唤的：星级就是选中的那档（精确到单星）；
        - 上次运行留下的 / 没走队列的：只能按 5-6 vs 1-4 粗判（is_star56）。
        好友分享的鬼王不走这里（照旧不受星级限制，不然白白浪费人家的好意）。
        """
        stars = self.config.meta_demon.meta_demon_config.battle_stars
        if stars == self.ALL_STARS:
            return True
        star = getattr(self, '_last_summon_star', 0) or self.read_own_boss_star(self.device.image)
        if star:
            if star in stars:
                return True
            logger.info(f'Own boss is {star} star, not in battle stars {sorted(stars)}')
            return False
        is_star56 = self.is_star56()
        if is_star56 and not (stars & self.HIGH_STARS):
            logger.info('Own boss is 5/6 star, but none of them selected')
            return False
        if not is_star56 and not (stars & self.LOW_STARS):
            logger.info('Own boss is 1-4 star, but none of them selected')
            return False
        return True

    def on_demon_panel(self) -> bool:
        """是否在超鬼王面板：与战斗 completion 的检查图一致，召唤按钮被暂时遮住时也能认出面板"""
        return (self.appear(self.I_FIND_DEMON) or self.appear(self.I_BATTLE_DEMON)
                or self.appear(self.I_CRAFTING_1))

    # YYS-md-entry: 入口图标下方多了「34时」倒计时角标，模板只取图标上半部（见 md_right_enter.png）。
    # 另外不再用 RightActivity.enter()：它找不到目标时会连点 10 次展开按钮，
    # 抛 GameTooManyClickError 触发整局重启（本号当前没有这个活动时就会这样空转）。
    def find_entry_icon(self, timeout: float = 20) -> bool:
        """在庭院右侧活动栏里找到超鬼王入口图标，返回是否找到"""
        timer = Timer(timeout).start()
        toggles = 0
        while not timer.reached():
            self.screenshot()
            if self.appear(self.I_RIGHT_ENTER):
                return True
            if self.ui_reward_appear_click():
                continue
            if toggles < 2 and self.appear(self.I_TOGGLE_BUTTON):
                logger.info(f'MetaDemon icon not in right activity bar, toggle it ({toggles + 1}/2)')
                self.click(self.I_TOGGLE_BUTTON, interval=1.5)
                toggles += 1
                continue
            sleep(1)
        logger.warning('MetaDemon entry icon not found in right activity bar')
        return False

    def enter_meta_demon(self) -> bool:
        """从庭院进入活动并等到超鬼王面板出现"""
        self.goto_page(page_main)
        if not self.find_entry_icon():
            return False
        # 点入口图标进活动页：图标消失说明页面已经切走，最多点几秒
        icon_timer = Timer(10).start()
        while not icon_timer.reached():
            self.screenshot()
            if not self.appear(self.I_RIGHT_ENTER):
                break
            self.appear_then_click(self.I_RIGHT_ENTER, interval=1)
        timer = Timer(60).start()
        # YYS-md-poster: 开场海报每章换皮，模板认不出时按固定点进面板，否则空等 60s 被判定卡死
        poster_timer = Timer(6).start()
        poster_clicks = 0
        while not timer.reached():
            self.screenshot()
            if self.on_demon_panel():
                return True
            if self.ui_reward_appear_click():
                continue
            if self.appear_then_click(self.I_UI_BACK_RED, interval=1.5):
                continue
            if self.appear_then_click(self.I_ENTER_ENSURE, interval=1):
                continue
            if self.appear_then_click(self.I_ENTER2, interval=1):
                continue
            if poster_clicks < 3 and poster_timer.reached():
                logger.info(f'MetaDemon poster not matched, click fixed point ({poster_clicks + 1}/3)')
                self.click(self.C_POSTER_ENTER, interval=1)
                poster_clicks += 1
                poster_timer.reset()
        logger.warning('Enter MetaDemon panel timeout')
        return False

    # ------------------------------------------------------------------------------------------------------------------
    # 每日上限 / 疲劳等待 / 击杀计数
    # ------------------------------------------------------------------------------------------------------------------
    @cached_property
    def md_state(self) -> MetaDemonState:
        return MetaDemonState(self.config.config_name)

    @staticmethod
    def next_server_reset(now: datetime = None) -> datetime:
        """下一个服务器刷新点（每天 09:00）"""
        now = now or datetime.now()
        target = now.replace(hour=9, minute=0, second=0, microsecond=0)
        if now >= target:
            target += timedelta(days=1)
        return target

    def wait_exhaustion_below(self, threshold: int, max_wait_minutes: int = 30, poll_seconds: float = 60) -> bool:
        """
        等疲劳降到阈值以下（每分钟 OCR 复查一次），用于「疲劳暂停阈值」功能。
        @return: True 已降到阈值以下；False 等待超时（调用方退出，按检查间隔重排）
        """
        timer = Timer(int(max_wait_minutes * 60)).start()
        while 1:
            if self.current_exhaustion() < threshold:
                return True
            if timer.reached():
                return False
            logger.info(f'Waiting for exhaustion to drop below {threshold} ...')
            sleep(poll_seconds)

    def wait_exhaustion_recover(self, max_wait_minutes: int = 120, poll_seconds: float = 60) -> bool:
        """
        疲劳已满但已有鬼王停在详情页：等疲劳恢复到可打（<=100）后继续。
        @return: True 已恢复；False 等待超时
        """
        timer = Timer(int(max_wait_minutes * 60)).start()
        while 1:
            if self.current_exhaustion() <= 100:
                logger.info('Exhaustion recovered, continue battling')
                return True
            if timer.reached():
                return False
            logger.info('Waiting for exhaustion to recover ...')
            sleep(poll_seconds)

    def back_to_demon_panel(self, timeout: float = 30) -> bool:
        """
        战斗结束后回到超鬼王面板。
        - 面板识别用 on_demon_panel（召唤/挑战/合成 任一可见），避免召唤按钮被遮时误判；
        - 黄返回最多点一次，防止连点把整个活动页退出到庭院；
        - 已经退到庭院则重新进入活动。
        """
        timer = Timer(timeout).start()
        yellow_clicked = False
        while not timer.reached():
            self.screenshot()
            if self.on_demon_panel():
                return True
            if self.appear(self.I_CHECK_MAIN):
                logger.info('back_to_demon_panel: fell back to courtyard, re-enter activity')
                return self.enter_meta_demon()
            if self.ui_reward_appear_click():
                continue
            if self.appear_then_click(self.I_UI_BACK_RED, interval=1.5):
                continue
            if not yellow_clicked and self.appear(self.I_UI_BACK_YELLOW):
                self.click(self.I_UI_BACK_YELLOW, interval=1.4)
                yellow_clicked = True
            sleep(0.5)
        return False

    def count_killed_demon(self, slot: str) -> bool:
        """
        刚打过某槽位的鬼王后，检查该槽位是否已变空；变空则计为“打掉一只”。
        @param slot: self / other1 / other2，None 直接返回 False
        """
        if not slot:
            return False
        if not self.back_to_demon_panel():
            logger.warning('count_killed_demon: back to demon panel timeout, skip counting')
            return False
        empty_img = {'self': self.I_BOSS_EMPTY,
                     'other1': self.I_BOSS_EMPTY_1,
                     'other2': self.I_BOSS_EMPTY_2}[slot]
        self.screenshot()
        if self.appear(empty_img):
            logger.info(f'Demon in slot [{slot}] killed')
            self.md_state.incr_demons_killed()
            return True
        return False

    # ------------------------------------------------------------------------------------------------------------------
    # 只召唤 + 分享
    # ------------------------------------------------------------------------------------------------------------------
    @property
    def share_entry(self):
        """分享入口：鬼王卡片上的“集结”（实机 1280x720 抓图，匹配 0.999）"""
        return self.I_BOSS_CONVENE

    @property
    def share_confirm(self):
        """集结面板的邀请按钮（与 GeneralInvite 的 I_INVITE_ENSURE 是同一张图，实机 0.999）"""
        return self.I_INVITE_ENSURE

    @property
    def share_panel(self):
        """集结面板是否已打开：只有这个面板有邀请按钮"""
        return self.I_INVITE_ENSURE

    def run_summon_and_share(self) -> bool:
        """
        本次运行只做两件事：召唤鬼王、把鬼王分享给 md_share.friends 里的玩家。
        不进入战斗，也不处理别人的鬼王。
        """
        logger.hr('MetaDemon summon & share only', 1)

        # 1. 已经有自己的鬼王：只补分享，不召唤
        if self.own_boss_exists():
            if self.appear(self.I_BOOS_PUBLIC):
                logger.info('Own boss is already public, skip share')
            else:
                logger.info('Own boss exists, only try to share')
                self.share_demon()
            return True

        # 2. 没有鬼王，检查召唤门票
        if not self.has_summon_ticket():
            logger.warning('No summon ticket, skip this run')
            return False

        # 3. 召唤
        if not self.find_demon(timeout=60):
            logger.warning('Summon demon failed')
            return False

        # 4. 分享
        self.share_demon()
        return True

    def own_boss_exists(self) -> bool:
        """当前是否已经有一只自己的鬼王"""
        self.screenshot()
        # 鬼王详情页（挑战按钮可见）说明已经有鬼王
        if self.appear(self.I_BATTLE_DEMON):
            return True
        # 主界面：I_BOSS_EMPTY 出现表示自己的鬼王槽位是空的
        return not self.appear(self.I_BOSS_EMPTY)

    def has_summon_ticket(self) -> bool:
        """检查召唤鬼王所需门票；OCR 失败时返回 True，交给召唤流程兜底"""
        self.screenshot()
        current, remain, total = self.O_MD_TICKET.ocr(self.device.image)
        logger.info(f'Summon ticket: current={current}, remain={remain}, total={total}')
        if total <= 0:
            logger.warning('Summon ticket OCR failed, try summon anyway')
            return True
        return current > 0

    def share_star_ok(self, star: int = None) -> bool:
        """
        YYS-md-star-multi: 当前这只鬼王该不该分享。
        @param star: 已知的星级；None 时自己取（刚召唤的 -> 队列结果；否则 -> 数面板卡片的星点）
        @return: True 可以分享；星级完全未知时呸退 is_star56 的 5-6 vs 1-4 粗判
        """
        stars = self.config.meta_demon.md_share.stars
        if stars == self.ALL_STARS:
            return True
        if star is None:
            star = getattr(self, '_last_summon_star', 0) or self.read_own_boss_star(self.device.image)
        if star:
            if star in stars:
                logger.info(f'Share demon: {star} star selected, go')
                return True
            logger.info(f'Share demon: {star} star not in selected {sorted(stars)}, skip')
            return False
        is_star56 = self.is_star56()
        if is_star56 and not (stars & self.HIGH_STARS):
            logger.info('Share demon: 5/6 star but none of them selected, skip')
            return False
        if not is_star56 and not (stars & self.LOW_STARS):
            logger.info('Share demon: 1-4 star but none of them selected, skip')
            return False
        return True

    def share_demon(self) -> bool:
        """
        把自己的鬼王分享给配置里的指定玩家。

        入口说明：
          - 主界面鬼王卡片上的“集结”图标（I_BOSS_CONVENE）目前先作为分享入口；
          - 好友面板的“确定/邀请”按钮复用 GeneralInvite 的 I_INVITE_ENSURE；
          - 如果实机发现入口或确认按钮不是这两个图，需要按实际截图补充
            I_MD_SHARE / I_MD_SHARE_ENSURE 后再替换这里。
                """
        con = self.config.meta_demon.md_share
        if not con.enable:
            logger.info('Share demon is disabled')
            return False

        friends = con.parse_friends()
        if not friends:
            logger.info('Share demon: no friend configured')
            return False

        # YYS-md-boss-star: 星级要在还停在面板时读（进了详情页卡片就没了）
        boss_star = getattr(self, '_last_summon_star', 0) or self.read_own_boss_star(self.device.image)

        # 没在详情页时先进入详情页，is_star56 依赖详情页的星级标记
        if not self.enter_boss_detail():
            logger.warning('Share demon: enter boss detail failed')
            return False

        if not self.share_star_ok(boss_star):
            return False

        shared = []
        for name in friends:
            if not self.open_share_panel():
                # 分享入口消失：一般是次数用完 / 已经分享过 / 该鬼王不可分享
                logger.info('Share demon: share entry not found, stop')
                break
            if self.share_to_friend(name):
                shared.append(name)
                logger.info(f'Share demon: share to [{name}] success')
            else:
                logger.warning(f'Share demon: share to [{name}] failed')

        # 分享成功不发通知（每5分钟一次太扰人）；需要提醒的只有“达到分享上限”等异常场景
        return bool(shared)

    def enter_boss_detail(self) -> bool:
        """从主界面点自己的鬼王卡片进入详情页"""
        if self.appear(self.I_BATTLE_DEMON):
            return True
        timer = Timer(10).start()
        while 1:
            self.screenshot()
            if self.appear(self.I_BATTLE_DEMON):
                return True
            if timer.reached():
                logger.warning('Share demon: enter boss detail timeout')
                return False
            # I_BOSS_EMPTY 这里是借用空槽位的坐标来点自己的鬼王卡片
            self.click(self.I_BOSS_EMPTY, interval=2)

    def open_share_panel(self) -> bool:
        """点集结按钮，直到集结面板真的打开（面板标志 = 邀请按钮可见）"""
        timer = Timer(10).start()
        while 1:
            self.screenshot()
            if self.appear(self.share_panel):
                return True
            if timer.reached():
                break
            if self.appear_then_click(self.share_entry, interval=1.5):
                continue

        # 详情页：进入详情后再尝试一次
        if not self.enter_boss_detail():
            return False
        timer.reset()
        while 1:
            self.screenshot()
            if self.appear(self.share_panel):
                return True
            if timer.reached():
                break
            if self.appear_then_click(self.share_entry, interval=1.5):
                continue

        logger.warning('Share demon: open convene panel failed, '
                       'check I_BOSS_CONVENE / I_INVITE_ENSURE assets')
        return False

    def share_to_friend(self, name: str) -> bool:
        """
        在已经打开的集结面板里选中 name，然后点邀请。
        先找“好友”页，找不到再找“寮友”页（点选后需看到青色菱形勾才算选中）。
        """
        selected = False
        for index in (1, 2):
            if not self.switch_friend_tab(index):
                continue
            if self.detect_select(name):
                selected = True
                break

        if not selected:
            logger.warning(f'Share demon: [{name}] not found in any tab')

        # 不论是否选中都要点邀请，否则面板关不掉
        self.click_invite()
        return selected

    def detect_select(self, name: str = None) -> bool:
        """
        在集结面板里选中好友 name。

        不走 GeneralInvite.detect_select：那边用 I_SELECTED（邀请面板的勾，ROI 在右列第三行）
        且 while 没有超时——集结面板里点了名字但匹配不到 I_SELECTED 会无限重点。
        这里改成最多 3 轮，每轮点完只等 2s 的菱形勾。
        """
        if not name:
            return False

        for _ in range(3):
            self.screenshot()
            self.O_FRIEND_NAME_1.keyword = name
            self.O_FRIEND_NAME_2.keyword = name
            clicked = self.ocr_appear_click(self.O_FRIEND_NAME_1, interval=1, exact=True)
            clicked = self.ocr_appear_click(self.O_FRIEND_NAME_2, interval=1, exact=True) or clicked
            if not clicked:
                logger.info(f'Share demon: [{name}] not in current tab')
                return False
            timer = Timer(2).start()
            while not timer.reached():
                self.screenshot()
                if self.appear(self.I_BOSS_CONVENE_SELECTED):
                    return True
            logger.warning(f'Share demon: clicked [{name}] but no selected mark, retry')
        return False

    def click_invite(self) -> bool:
        """点邀请并等面板关闭；关不掉就再点，最多 3 次"""
        for _ in range(3):
            self.screenshot()
            if not self.appear(self.share_confirm):
                return True
            self.click(self.share_confirm, interval=1)
            timer = Timer(3).start()
            while not timer.reached():
                self.screenshot()
                if not self.appear(self.share_confirm):
                    return True
        logger.warning('Share demon: invite clicked but panel still open')
        return False

    def switch_friend_tab(self, index: int) -> bool:
        """
        切到好友(index=1) / 寮友(index=2) 页。
        以 tab 的“选中态”资产为准（未选中的 tab 是淡色，匹配不上）。
        """
        if index == 1:
            click, active = self.C_CONVENE_TAB_1, self.I_BOSS_CONVENE_TAB_1
        else:
            click, active = self.C_CONVENE_TAB_2, self.I_BOSS_CONVENE_TAB_2
        timer = Timer(4).start()
        while 1:
            self.screenshot()
            if self.appear(active):
                return True
            if timer.reached():
                logger.warning(f'Share demon: switch to tab {index} timeout')
                return False
            if self.click(click, interval=1):
                continue

    def exit_meta_demon(self):
        """退出超鬼王活动，回到庭院"""
        self.screenshot()
        if self.appear(self.I_CHECK_MAIN):
            return

        # 正常情况下面板已经关了；异常时兜底关一次
        self.ui_click_until_disappear(self.share_confirm, interval=1)

        # 详情页 / 活动主页：通用返回，直到回到庭院
        timer = Timer(15).start()
        while not timer.reached():
            self.screenshot()
            if self.appear(self.I_CHECK_MAIN):
                return
            if self.appear_then_click(self.I_UI_BACK_RED, interval=1.5):
                continue
            if self.appear_then_click(self.I_UI_BACK_YELLOW, interval=1.4):
                continue
            break

        logger.warning('Exit MetaDemon timeout')

    def current_exhaustion(self) -> int:
        self.screenshot()
        cu, res, total = self.O_MD_EXHAUSTION.ocr(self.device.image)
        return int(cu)

    def buy_tea(self):
        pass

    def crafting(self):
        """
        把一星合成二星
        @return:
        """
        logger.info('Star crafting 1 star to 2 star')
        self.ui_click(self.I_CRAFTING_1, self.I_CRAFTING_START, interval=1.5)
        timer = Timer(3).start()
        count = 0
        while 1:
            self.screenshot()
            if self.ui_reward_appear_click():
                timer.reset()
                continue
            if timer.reached() or count > 3:
                break
            if not self.ocr_appear(self.O_CRAFTING_CARD_1):
                break
            if self.appear(self.I_CRAFTING_EMPTY) or self.appear(self.I_CRAFTING_EMPTY_NEW):
                if self.appear_then_click(self.I_CRAFTING_CARD_STAR_1, interval=1):
                    continue
            else:
                self.appear_then_click(self.I_CRAFTING_START, interval=3)
                count += 1
                timer.reset()
                continue
        logger.info('Finish star crafting')
        self.ui_click_until_disappear(self.I_UI_BACK_RED, interval=1)
        sleep(0.5)

    def find_demon(self, timeout: float = None) -> bool:
        """
        召唤鬼王
        @param timeout: 召唤超时时间（秒），None 表示不超时（保持原有行为）
        @return:
        """
        logger.info('Find demon')
        # YYS-md-star14 part2 / YYS-md-star-multi: 先走召唤队列挑之眼，没得挑就不召唤
        # （星级判定见 eye_queue_plan / detect_eye_cards）。
        use_eye_queue, queue_stars = self.active_star_plan()
        self._last_summon_star = 0
        if use_eye_queue:
            ok, star = self.summon_by_eye_queue(queue_stars)
            if not ok:
                logger.warning(f'No usable eye in queue (stars={sorted(queue_stars)}), skip summon')
                return False
            self._last_summon_star = star
        timer = Timer(timeout).start() if timeout else None
        while 1:
            self.screenshot()
            if self.appear(self.I_BATTLE_DEMON) and not self.appear(self.I_BOSS_EMPTY):
                break
            if timer and timer.reached():
                logger.warning('Find demon timeout')
                return False
            if self.appear_then_click(self.I_FIND_DEMON, interval=3.5):
                continue
        self.screenshot()
        if self.is_star56():
            logger.info('Star 5 or 6 demon found')
            timer = Timer(10).start()
            detect_full_name = ''
            while 1:
                sleep(0.4)
                self.screenshot()
                detect_full_name = self.O_MD_FULL_NAME.ocr_single(self.device.image)
                if detect_full_name:
                    break
                if timer.reached():
                    logger.warning('OCR demon name timeout')
                    break
            logger.info(f'召唤到高星鬼王: {detect_full_name}')
            self.config.notifier.push(content=f'召唤到高星鬼王: {detect_full_name}', title='超鬼王')
        return True

    # ------------------------------------------------------------------------------------------------------------------
    # YYS-md-damage-boost：挑战 5/6 星前校正「2.5倍伤害」开关
    # ------------------------------------------------------------------------------------------------------------------
    DAMAGE_BOOST_CIRCLE_OFFSET = 22   # 圆圈中心在文字左边界左边这么多（实机量出，误差 1px）

    def damage_boost_state(self):
        """
        读当前「2.5倍伤害」状态，并记下点击点。
        那一行会随右侧「阵容名」宽度左右偏移（实机 11-15 帧文字在 x=1170，
        今天的帧在 x=1155），所以必须用匹配到的位置算点击点，不能写死坐标。
        @return: True 已开启 / False 未开启 / None 这一行不在（不在鬼王详情页）
        """
        if not self.appear(self.I_MD_DAMAGE_TEXT):
            return None
        front = self.I_MD_DAMAGE_TEXT.roi_front
        self._boost_click = (front[0] - self.DAMAGE_BOOST_CIRCLE_OFFSET, front[1] + front[3] // 2)
        # 只认 OFF 态模板：行在但 OFF 圆找不到 = 已开启（二态，不需要 ON 模板）
        return not self.appear(self.I_MD_DAMAGE_OFF)

    def ensure_damage_boost(self, enable: bool, retries: int = 3) -> bool:
        """
        把「2.5倍伤害」校正到配置要求的状态。
        @param enable: True 要求开启；False 要求关闭
        @return: True 状态已正确；False 没找到那一行或反复点不过去
        """
        for i in range(retries):
            self.screenshot()
            on = self.damage_boost_state()
            if on is None:
                logger.warning('Damage boost row not found (not on boss detail page), skip correcting')
                return False
            if on == enable:
                logger.info(f'2.5x damage boost already {"on" if enable else "off"}')
                return True
            x, y = self._boost_click
            logger.info(f'2.5x damage boost is {"on" if on else "off"}, '
                        f'click ({x}, {y}) to turn {"on" if enable else "off"} ({i + 1}/{retries})')
            self.device.click(x, y)
            # 别把 'Click' 存进 click_record，同键攒到 10 次会抛 GameTooManyClickError
            self.device.click_record_remove('Click')
            sleep(0.8)
        logger.warning(f'2.5x damage boost still not {"on" if enable else "off"} after {retries} clicks')
        return False

    def battle_boss(self, group: int = None, team: int = None) -> bool:
        """
        战斗流程不再自己写 while 循环，全部交给 battle_wait 的策略化钩子：
          prepare/preset  准备阶段与预设队伍（5/6 星按推荐阵容切队）
          success/failure 超鬼王自带的结算界面（I_MD_WIN / I_MD_BATTLE_FAILURE）
          idle            战斗中给鬼王上标记
        @param group: 预设组，与 team 同时为 None 时不切预设队伍
        @param team:  预设队伍，与 group 同时为 None 时不切预设队伍
        @return: True 战斗胜利，False 战斗失败
        """
        logger.info('Battle boss')
        self.ui_click(self.I_TEAM_LOCK, self.I_TEAM_UNLOCK, interval=1.5, timeout=5)
        self.ui_click_until_disappear(self.I_BATTLE_DEMON, interval=1.8)
        # 任务级战斗计数：本场是第几场（和旧日志 Current count 对齐）
        count = runtime.pub_ctx.per_task.count if runtime.pub_ctx else 0
        logger.info(f'Current count: {count + 1}')

        battle_config = GeneralBattleConfig()
        battle_config.lock_team_enable = False
        # 针对5/6星的挑战
        if group is not None and team is not None:
            battle_config.preset_enable = True
            battle_config.preset_group = group
            battle_config.preset_team = team
            # 每只5/6星鬼王的推荐阵容不同，而预设队伍默认是按任务只切一次的，
            # 这里只复位 preset 的任务级状态，per_task.count 保持累加
            PerTaskPreset.reset_preset_state(self)

        strategies, options = self.loadout_from_config(battle_config)
        strategies['success'] = 'metademon'
        strategies['failure'] = 'metademon'
        strategies['idle'] = 'metademon'
        options['completion'].check_imgs = [self.I_CRAFTING_1, self.I_FIND_DEMON, self.I_BATTLE_DEMON]

        self.loadout_show((strategies, options))
        self.boss_mark_reset()
        with battle_wait_strategy(**strategies), battle_wait_options(**options):
            win = self.battle_wait()
        logger.info(f'Battle boss win: {win}, current count: {runtime.pub_ctx.per_task.count}')
        return win

    # ------------------------------------------------------------------------------------------------------------------
    # battle_wait 钩子：超鬼王自己的结算界面与战中行为
    # ------------------------------------------------------------------------------------------------------------------
    def _bw_success_metademon(self, pub: PublicContext, pri: PrivateContext) -> HookSignal:
        if not self.appear(self.I_MD_WIN):
            return HookSignal.CONTINUE
        logger.info('Win battle')
        while 1:
            self.screenshot()
            if not self.appear(self.I_MD_WIN):
                break
            self.click(self.I_MD_WIN)
            sleep(0.5)
        pub.per_battle.success = BattleResult.SUCCESS
        return runtime.hook_enabled_update(
            enable=('completion',),
            disable=('success', 'failure'),
        )

    def _bw_failure_metademon(self, pub: PublicContext, pri: PrivateContext) -> HookSignal:
        if not self.appear(self.I_MD_BATTLE_FAILURE):
            return HookSignal.CONTINUE
        logger.warning('False battle')
        self.ui_click_until_disappear(self.I_MD_BATTLE_FAILURE)
        pub.per_battle.success = BattleResult.FAILURE
        return runtime.hook_enabled_update(
            enable=('completion',),
            disable=('success', 'failure'),
        )

    def _bw_idle_metademon(self, pub: PublicContext, pri: PrivateContext) -> HookSignal:
        if self.is_in_real_battle(False):
            self.boss_mark()
        return HookSignal.CONTINUE


if __name__ == '__main__':
    from module.config.config import Config
    from module.device.device import Device

    c = Config('oas1')
    d = Device(c)
    t = ScriptTask(c, d)

    t.run()

