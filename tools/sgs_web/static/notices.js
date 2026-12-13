"use strict";
/* mo-caozhi 票 01 / FW02 / F1：**私有**的「区域中指定牌不足，获取失败」瞬时提示。
 *
 * 事实来源 = 服务端 `view.notices`（`projection.notices_after`：**已按查看者过滤**，只会有
 * `seat == human_seat` 的那几条，旁观者一条都收不到）。本脚本只做三件事：
 *
 *   ① 按 `notice_id` 去重——轮询重叠 / 同一批里重复下发都不会闪两次（服务端仍按记录游标
 *      节流，这里是第二道闸）；
 *   ② 把 F1 文案写进 `#t-notice`（提示条**上方**一行红字，样式见 `style.css`）；
 *   ③ 2 秒后渐淡（`.fade`，350ms 过渡）再清空。
 *
 * **不阻塞提交、不进日志、不改询问状态**：它只是一行会自己消失的字。文案只有这一份
 * （F1 统一文案），引擎与投影都给事实、不给字。
 */

const NOTICE_TEXT = "区域中指定牌不足，获取失败";
/** 停留时长（F1 口径：2 秒后渐淡消失）。 */
const NOTICE_HOLD_MS = 2000;
/** 渐淡时长：与 `style.css` 的 `.prompt-notice` 过渡同值（两处任一改动都要对齐）。 */
const NOTICE_FADE_MS = 350;

/** 已经放过的 `notice_id`（去重闸；换会话时清空——新引擎的号从 1 重新发）。 */
const noticeSeen = new Set();
/** 停留计时器 / 清空计时器（后到的一条替换先到的那条，不排队、不叠字）。 */
let noticeHoldTimer = null;
let noticeClearTimer = null;

/** 提示节点（静态节点在 `index.html` 的提示条上方；缺失时静默降级，不抛错）。 */
function noticeNode() {
  return typeof $ === "function" ? $("t-notice") : null;
}

/**
 * 放一条提示。返回**是否真的显示**（已被去重 / 节点缺失 ⇒ `false`）。
 * 事实形状 = `{seq, notice_id, seat, wanted, taken, zones}`（`sgs_web.projection.notices_after`）。
 */
function showNotice(notice) {
  const id = Number(notice && notice.notice_id);
  if (!Number.isFinite(id)) return false;
  if (noticeSeen.has(id)) return false;
  noticeSeen.add(id);
  const node = noticeNode();
  if (!node) return false;
  node.textContent = NOTICE_TEXT;
  node.classList.remove("fade");
  node.classList.add("show");
  if (noticeHoldTimer !== null) window.clearTimeout(noticeHoldTimer);
  if (noticeClearTimer !== null) window.clearTimeout(noticeClearTimer);
  noticeClearTimer = null;
  noticeHoldTimer = window.setTimeout(() => {
    noticeHoldTimer = null;
    node.classList.remove("show");
    node.classList.add("fade");
    noticeClearTimer = window.setTimeout(() => {
      noticeClearTimer = null;
      node.textContent = "";
      node.classList.remove("fade");
    }, NOTICE_FADE_MS);
  }, NOTICE_HOLD_MS);
  return true;
}

/** 一次视图载荷里的全部提示（`session.js:applyView` 的唯一调用口）。返回显示了几条。 */
function applyNotices(list) {
  let shown = 0;
  for (const notice of list || []) {
    if (showNotice(notice)) shown += 1;
  }
  return shown;
}

/** 换会话（新局 / 读档 / 回放另一局）：去重表与在挂的计时器都属于上一局。 */
function resetNotices() {
  noticeSeen.clear();
  if (noticeHoldTimer !== null) window.clearTimeout(noticeHoldTimer);
  if (noticeClearTimer !== null) window.clearTimeout(noticeClearTimer);
  noticeHoldTimer = null;
  noticeClearTimer = null;
  const node = noticeNode();
  if (node) {
    node.textContent = "";
    node.classList.remove("show", "fade");
  }
}
