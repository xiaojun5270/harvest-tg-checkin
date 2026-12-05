"use strict";

const byId = (id) => document.getElementById(id);
const stateLabels = { queued: "排队中", running: "执行中", success: "成功", failed: "失败",
  uncertain: "待确认", unmatched: "已回复", skipped: "已跳过" };
let session = null;
let challenge = null;
let authorized = false;
let editingBot = null;
let refreshTimer;
let codeRetryAt = 0;
let codeWaitTimer;

function requiresTelegram(button) {
  return button.dataset.telegram === "true" || button.id === "run-all" || button.id === "discover-bots";
}

function codeWaitSeconds() {
  return Math.max(0, Math.ceil((codeRetryAt - Date.now()) / 1000));
}

function showCodeWait(seconds) {
  if (!Number.isFinite(seconds) || seconds <= 0) return;
  codeRetryAt = Math.max(codeRetryAt, Date.now() + seconds * 1000);
  clearTimeout(codeWaitTimer);
  function tick() {
    const remaining = codeWaitSeconds();
    const button = byId("send-code");
    button.disabled = remaining > 0;
    button.textContent = remaining ? remaining + " 秒后可重新发送" : "发送验证码";
    if (remaining) codeWaitTimer = setTimeout(tick, 1000);
  }
  tick();
}

function message(id, text = "", error = false) {
  const element = byId(id);
  element.textContent = text;
  element.classList.toggle("error", error);
}

async function request(path, data, method = data ? "POST" : "GET") {
  const current = session;
  const headers = {};
  if (current) headers.Authorization = "Bearer " + current.token;
  if (data) headers["Content-Type"] = "application/json";
  const response = await fetch(path, {
    method, headers, body: data ? JSON.stringify(data) : undefined,
    signal: current?.abort.signal, cache: "no-store",
  });
  const result = await response.json().catch(() => ({}));
  if (current?.abort.signal.aborted) throw new DOMException("", "AbortError");
  if (!response.ok) {
    const detail = response.status === 401 ? "访问令牌无效，请检查后重新连接。" : result.detail;
    const error = new Error(typeof detail === "string" ? detail : "服务请求失败（" + response.status + "）。");
    if (response.status === 429) error.retryAfter = Number(result.retry_after || response.headers.get("Retry-After"));
    throw error;
  }
  return result;
}

async function action(button, feedback, work) {
  if (button.disabled) return;
  button.disabled = true;
  message(feedback);
  try {
    await work();
  } catch (error) {
    if (button.id === "send-code") showCodeWait(error.retryAfter);
    if (error.name !== "AbortError") message(feedback, error.message || "连接失败，请重试。", true);
  } finally {
    button.disabled = (requiresTelegram(button) && !authorized)
      || (button.id === "send-code" && codeWaitSeconds() > 0);
  }
}

function handleForm(id, feedback, work) {
  const form = byId(id);
  form.addEventListener("submit", (event) => {
    event.preventDefault();
    action(form.querySelector("button"), feedback, work);
  });
}

function setLoginState(step, account = null) {
  authorized = step === "authorized";
  byId("phone-form").hidden = authorized || step === "checking";
  byId("code-form").hidden = step !== "code_required";
  byId("password-form").hidden = step !== "password_required";
  const name = account?.username ? "@" + account.username : account?.first_name || "";
  byId("telegram-status").textContent = authorized ? "已授权 " + name
    : step === "checking" ? "正在查询授权状态…" : "等待 Telegram 授权";
  byId("run-all").disabled = !authorized;
  byId("discover-bots").disabled = !authorized;
}

function finishLogin(result) {
  challenge = result.challenge ?? null;
  setLoginState(result.state, result.account);
  if (result.state === "authorized") {
    byId("phone-form").reset();
    byId("code-form").reset();
    byId("password-form").reset();
    message("telegram-message", "Telegram 登录成功。");
  } else if (result.state === "code_required") {
    showCodeWait(result.retry_after);
    message("telegram-message", result.code_hint || "请在 Telegram 官方客户端查看登录验证码。");
    byId("code").focus();
  } else if (result.state === "password_required") {
    message("telegram-message", "此账号开启了两步验证。");
    byId("password").focus();
  }
}

handleForm("access-form", "access-message", async () => {
  clearSession();
  session = {
    token: byId("token").value.trim(), abort: new AbortController(), avatarRequests: new Map(), avatarURLs: new Set(),
  };
  const bots = await request("/api/v1/bots");
  byId("access-form").reset();
  byId("access").hidden = true;
  byId("workspace").hidden = false;
  setLoginState("checking");
  renderBots(bots);
  refreshJobs().catch(reportJobError);
  loadWecomChannel().catch((error) => {
    if (error.name !== "AbortError") message("wecom-message", error.message, true);
  });
  try {
    const result = await request("/api/v1/telegram/status");
    setLoginState(result.authorized ? "authorized" : "", result.account);
    renderBots(bots);
  } catch (error) {
    if (error.name !== "AbortError") {
      setLoginState("");
      message("telegram-message", error.message, true);
    }
  }
});

byId("disconnect").addEventListener("click", () => {
  clearSession();
  challenge = null;
  clearTimeout(refreshTimer);
  setLoginState("");
  byId("workspace").hidden = true;
  byId("access").hidden = false;
  replaceAvatarList(byId("bots"), []);
  byId("jobs").replaceChildren();
  closeEditor();
  closeDiscovery();
  for (const id of ["phone-form", "code-form", "password-form"]) byId(id).reset();
  for (const id of ["telegram-message", "bot-message", "job-message", "wecom-channel", "wecom-message"]) message(id);
  byId("token").focus();
});

handleForm("phone-form", "telegram-message", async () => {
  finishLogin(await request("/api/v1/telegram/login/start", { phone: byId("phone").value.trim() }));
  if (authorized) await refreshBots();
});
handleForm("code-form", "telegram-message", async () => {
  const code = byId("code").value.trim();
  byId("code-form").reset();
  finishLogin(await request("/api/v1/telegram/login/code", { challenge, code }));
  if (authorized) await refreshBots();
});
handleForm("password-form", "telegram-message", async () => {
  const password = byId("password").value;
  byId("password-form").reset();
  finishLogin(await request("/api/v1/telegram/login/password", { challenge, password }));
  if (authorized) await refreshBots();
});

function element(tag, text, className = "") {
  const node = document.createElement(tag);
  node.textContent = text;
  if (className) node.className = className;
  return node;
}

function clearSession() {
  if (!session) return;
  session.abort.abort();
  for (const url of session.avatarURLs) URL.revokeObjectURL(url);
  session = null;
}

function avatarURL(current, path, key) {
  if (current.avatarRequests.has(key)) return current.avatarRequests.get(key);
  const pending = (async () => {
    const response = await fetch(path, {
      headers: { Authorization: "Bearer " + current.token, Accept: "image/jpeg" },
      signal: current.abort.signal, mode: "same-origin", redirect: "error", cache: "no-store",
    });
    if (response.status === 404) return null;
    if (!response.ok) throw new Error("读取 Bot 头像失败");
    const photo = await response.blob();
    if (current.abort.signal.aborted || photo.type !== "image/jpeg" || !photo.size || photo.size > 1048576) return null;
    const url = URL.createObjectURL(photo);
    current.avatarURLs.add(url);
    return url;
  })().catch(() => {
    current.avatarRequests.delete(key);
    return null;
  });
  current.avatarRequests.set(key, pending);
  return pending;
}

const visibleAvatars = new WeakMap();
const avatarObserver = new IntersectionObserver((entries) => {
  for (const entry of entries) {
    if (!entry.isIntersecting) continue;
    const load = visibleAvatars.get(entry.target);
    avatarObserver.unobserve(entry.target);
    visibleAvatars.delete(entry.target);
    if (entry.target.isConnected) load?.();
  }
}, { rootMargin: "100px" });

function botAvatar(path, key = path) {
  const avatar = element("span", "", "bot-avatar");
  avatar.setAttribute("aria-hidden", "true");
  const current = session;
  if (path && current && authorized) {
    visibleAvatars.set(avatar, async () => {
      const url = await avatarURL(current, path, key);
      if (!url || current !== session || !avatar.isConnected) return;
      const image = document.createElement("img");
      image.alt = "";
      image.decoding = "async";
      image.addEventListener("error", () => image.remove(), { once: true });
      image.src = url;
      avatar.append(image);
    });
    avatarObserver.observe(avatar);
  }
  return avatar;
}

function replaceAvatarList(list, rows) {
  for (const avatar of list.querySelectorAll(".bot-avatar")) {
    avatarObserver.unobserve(avatar);
    visibleAvatars.delete(avatar);
  }
  list.replaceChildren(...rows);
}

function botIdentity(bot, tag = "div") {
  const info = element(tag, "", "bot-identity");
  const username = "@" + bot.username;
  info.append(element("strong", bot.name || username));
  if (bot.name) info.append(element("span", username, "meta"));
  return info;
}

function stateBadge(label, state) {
  const badge = element("span", label, "state-badge");
  badge.dataset.state = state;
  return badge;
}

function renderBots(bots) {
  const rows = bots.map((bot) => {
    const row = element("li", "", "bot-card");
    const top = element("div", "", "bot-card-header");
    const avatarPath = "/api/v1/bots/" + bot.id + "/avatar";
    top.append(botAvatar(avatarPath, avatarPath + ":" + bot.username), botIdentity(bot));

    const plan = element("div", "", "bot-plan");
    plan.append(element("span", bot.schedule ? "定时 " + bot.schedule : "手动签到"),
      stateBadge(bot.enabled ? "已启用" : "已停用", bot.enabled ? "success" : "skipped"));

    const buttons = element("div", "", "bot-actions");
    const edit = element("button", "编辑", "secondary");
    edit.addEventListener("click", () => {
      closeDiscovery();
      openEditor(bot);
    });
    const run = element("button", "签到");
    run.dataset.telegram = "true";
    run.disabled = !authorized || !bot.enabled;
    run.addEventListener("click", () => action(run, "bot-message", async () => {
      const result = await request("/api/v1/bots/" + bot.id + "/run", {});
      message("bot-message", "已提交签到 #" + result.job_id + "，请查看执行记录。");
      await refreshJobs();
    }));
    buttons.append(edit, run);
    row.append(top, plan, buttons);
    return row;
  });
  replaceAvatarList(byId("bots"), rows.length ? rows : [element("li", "暂无 Bot，点上方添加。", "empty-card meta")]);
}

async function refreshBots() {
  renderBots(await request("/api/v1/bots"));
}

function openEditor(bot = null) {
  editingBot = bot;
  byId("bot-form").reset();
  byId("editor-title").textContent = bot ? "编辑 Bot" : "添加 Bot";
  if (bot) {
    byId("username").value = bot.username;
    byId("bot-name").value = bot.name;
    byId("commands").value = bot.commands.join("\n");
    byId("schedule").value = bot.schedule || "";
    byId("enabled").checked = bot.enabled;
    for (const day of byId("weekdays").querySelectorAll("input")) day.checked = bot.weekdays.includes(Number(day.value));
  }
  byId("bot-form").hidden = false;
  byId("username").focus();
}

function closeEditor() {
  byId("bot-form").hidden = true;
  byId("bot-form").reset();
  editingBot = null;
}

function closeDiscovery() {
  byId("discover-form").hidden = true;
  replaceAvatarList(byId("discovered-bots"), [element("legend", "Telegram 会话（含归档）")]);
}

byId("discover-bots").addEventListener("click", () => action(byId("discover-bots"), "bot-message", async () => {
  closeEditor();
  closeDiscovery();
  message("bot-message", "正在读取 Telegram 会话及归档…");
  const [discovered, configured] = await Promise.all([
    request("/api/v1/telegram/bots"),
    request("/api/v1/bots"),
  ]);
  const excluded = new Set(configured.map((bot) => bot.username.toLowerCase()));
  const options = [];
  for (const bot of discovered) {
    const username = bot.username.toLowerCase();
    if (excluded.has(username)) continue;
    excluded.add(username);
    const checkbox = document.createElement("input");
    checkbox.type = "checkbox";
    checkbox.value = username;
    checkbox.dataset.name = [...(bot.name || "")].slice(0, 100).join("");
    const option = element("label", "", "discovery-option");
    const avatarPath = /^\/api\/v1\/telegram\/bots\/[0-9]+\/avatar\/-?[0-9]+$/.test(bot.avatar_path)
      ? bot.avatar_path : null;
    option.append(checkbox, botAvatar(avatarPath), botIdentity({ ...bot, username }, "span"));
    options.push(option);
  }
  if (options.length) {
    replaceAvatarList(byId("discovered-bots"), [element("legend", "Telegram 会话（含归档）"), ...options]);
    byId("discover-form").hidden = false;
    message("bot-message", "已找到 " + options.length + " 个可添加的 Bot。");
  } else {
    message("bot-message", "当前会话中没有可添加的 Bot。可以先在 Telegram 打开目标 Bot 的会话。");
  }
}));
byId("close-discovery").addEventListener("click", closeDiscovery);
handleForm("discover-form", "bot-message", async () => {
  const selected = Array.from(byId("discovered-bots").querySelectorAll("input:checked"), (item) => ({
    username: item.value, name: item.dataset.name,
  }));
  if (!selected.length) throw new Error("请选择至少一个 Bot。");
  const result = await request("/api/v1/bots/import", selected);
  closeDiscovery();
  message("bot-message", "已添加 " + result.imported + " 个 Bot" + (result.skipped ? "，跳过 " + result.skipped + " 个已添加的 Bot。" : "。"));
  await refreshBots();
});

byId("add-bot").addEventListener("click", () => {
  closeDiscovery();
  openEditor();
});
byId("cancel-edit").addEventListener("click", closeEditor);
handleForm("bot-form", "bot-message", async () => {
  const { id, ...previous } = editingBot || {};
  const payload = {
    ...previous, username: byId("username").value, name: byId("bot-name").value,
    commands: byId("commands").value.split(/\r?\n/).map((line) => line.trim()).filter(Boolean),
    enabled: byId("enabled").checked, schedule: byId("schedule").value || null,
    weekdays: Array.from(byId("weekdays").querySelectorAll("input:checked"), (day) => Number(day.value)),
  };
  if (!payload.commands.length) throw new Error("至少输入一条签到命令。");
  if (!payload.weekdays.length) {
    if (payload.schedule) throw new Error("请选择至少一个定时星期。");
    payload.weekdays = [1, 2, 3, 4, 5, 6, 7];
  }
  await request(id ? "/api/v1/bots/" + id : "/api/v1/bots", payload, id ? "PUT" : "POST");
  closeEditor();
  message("bot-message", "Bot 配置已保存。");
  await refreshBots();
});

byId("run-all").addEventListener("click", () => action(byId("run-all"), "bot-message", async () => {
  const result = await request("/api/v1/bots/run-all", {});
  const pending = result.pending_confirmation.length;
  message("bot-message", "已提交 " + result.jobs.length + " 项签到" + (pending ? "，" + pending + " 项待确认。" : "。"));
  await refreshJobs();
}));

function reportJobError(error) {
  if (error.name !== "AbortError") message("job-message", error.message, true);
}

async function refreshJobs() {
  clearTimeout(refreshTimer);
  const jobs = await request("/api/v1/jobs?limit=20");
  const rows = jobs.map((job) => {
    const row = element("li", "", "job-card");
    const top = element("div", "", "item-top");
    top.append(element("strong", "#" + job.id + " · @" + job.username),
      stateBadge(stateLabels[job.state] || job.state, job.state));
    const date = new Date(job.created_at).toLocaleString("zh-CN");
    row.append(top, element("p", date + " · " + (job.trigger === "manual" ? "手动" : "定时"), "meta"));
    if (job.result?.message) row.append(element("p", job.result.message, "meta"));
    const notificationLabels = {
      pending: "企业微信通知发送中", sent: "企业微信通知已发送",
      failed: "企业微信通知发送失败", not_configured: "企业微信通知渠道待配置",
    };
    const status = job.result?.notification_status || job.result?.notification;
    if (notificationLabels[status]) {
      const detail = job.result.notification_detail;
      row.append(element("p", [notificationLabels[status], detail].filter(Boolean).join(" · "), "meta"));
    }
    if (job.result?.replies?.length) {
      const details = element("details", "");
      const text = job.result.replies.map((reply) => [reply.command, reply.response].join("\n")).join("\n\n");
      details.append(element("summary", "查看 Bot 回复"), element("pre", text));
      row.append(details);
    }
    return row;
  });
  byId("jobs").replaceChildren(...(rows.length ? rows : [element("li", "暂无执行记录。", "empty-card meta")]));
  if (jobs.some((job) => job.state === "queued" || job.state === "running"
    || (job.result?.notification_status === "pending" && Date.now() - Date.parse(job.finished_at) < 60000))) {
    refreshTimer = setTimeout(() => refreshJobs().catch(reportJobError), 3500);
  }
}

async function loadWecomChannel() {
  const result = await request("/api/v1/notifications/wecom");
  const labels = { harvest: "通过 Harvest 企业微信渠道转发", webhook: "通过企业微信群机器人发送" };
  byId("wecom-channel").textContent = labels[result.channel] || "请在部署配置中设置企业微信通知渠道";
}

byId("wecom-test").addEventListener("click", () => action(byId("wecom-test"), "wecom-message", async () => {
  await request("/api/v1/notifications/wecom/test", {});
  message("wecom-message", "企业微信测试通知已发送。");
}));
byId("reload").addEventListener("click", () => action(byId("reload"), "job-message", refreshJobs));
request("/version").then((info) => {
  byId("version").textContent = "版本 " + info.version + " · 构建 " + (info.revision?.slice(0, 12) || "未标记");
}).catch(() => { byId("version").textContent = "暂时无法读取版本"; });
