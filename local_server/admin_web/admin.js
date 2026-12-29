"use strict";

const $ = (id) => document.getElementById(id);
const state = {
  page: "overview",
  admin: null,
  initialized: true,
  overview: null,
  refreshing: false,
};
const pages = {
  overview: ["运行概览", "工作台", "核对当前服务、客户端与存档。"],
  services: [
    "服务实例",
    "每个进程，清楚可见",
    "按端口和数据库核对服务，避免重复启动。",
  ],
  players: [
    "账号与角色",
    "查找玩家存档",
    "读取当前游戏数据库中的账号、角色和最近进图记录。",
  ],
  realms: [
    "区服规划",
    "从一个测试服，到多个世界",
    "记录逻辑区服、开服节奏和合服关系。",
  ],
  backups: [
    "存档备份",
    "为每次改动留一份底稿",
    "使用 SQLite 在线备份，完成后核对数据库完整性。",
  ],
  logs: [
    "日志与操作",
    "追踪发生过的操作",
    "查看后台托管服务的输出和管理操作记录。",
  ],
  deployment: [
    "部署连接",
    "一个入口，连接部署能力",
    "当前管理本机服务，接入 AMP，并为 Pterodactyl 保留适配边界。",
  ],
  notes: [
    "开发笔记",
    "把进度留在项目里",
    "每次开发、启动和发布前核对本文，工作完成后更新。",
  ],
};
const escape = (value) =>
  String(value ?? "—").replace(
    /[&<>"']/g,
    (c) =>
      ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[
        c
      ],
  );
const pill = (text, kind = "") =>
  '<span class="pill ' + kind + '">' + escape(text) + "</span>";
const empty = (text) => '<div class="empty">' + escape(text) + "</div>";
const time = (value) =>
  value
    ? new Date(value * 1000).toLocaleString("zh-CN", { hour12: false })
    : "尚未进图";
const enteredTime = (value) => (value ? time(value / 1e9) : "尚未进图");
const size = (value) =>
  value >= 1024 * 1024
    ? (value / 1024 / 1024).toFixed(1) + " MB"
    : (value / 1024).toFixed(0) + " KB";
const panel = (title, content, extra = "", subtitle = "") =>
  '<article class="panel"><div class="panel-head"><div><h2>' +
  escape(title) +
  "</h2>" +
  (subtitle ? '<p class="subtitle">' + escape(subtitle) + "</p>" : "") +
  "</div>" +
  extra +
  "</div>" +
  content +
  "</article>";
const table = (heads, rows) =>
  '<div class="table-wrap"><table><thead><tr>' +
  heads.map((h) => "<th>" + escape(h) + "</th>").join("") +
  "</tr></thead><tbody>" +
  rows.join("") +
  "</tbody></table></div>";
const button = (text, action, data = "", className = "") =>
  '<button class="' +
  className +
  '" data-action="' +
  action +
  '" ' +
  data +
  ">" +
  escape(text) +
  "</button>";

async function api(path, options = {}) {
  const headers = { "Content-Type": "application/json", ...options.headers };
  if (state.admin) headers["X-CSRF-Token"] = state.admin.csrf;
  const response = await fetch("/api/" + path, { ...options, headers });
  const result = await response.json();
  if (!response.ok) {
    if (response.status === 401 && state.admin) {
      state.admin = null;
      showAuth();
    }
    throw new Error(result.error || "请求失败");
  }
  return result;
}

function notice(message, success = false) {
  $("notice").hidden = false;
  $("notice").className = "notice" + (success ? " success" : "");
  $("notice").textContent = message;
}

function showAuth() {
  $("workspace").hidden = true;
  $("auth").hidden = false;
  $("auth-title").textContent = state.initialized ? "登录工作台" : "建立管理员";
  $("auth-description").textContent = state.initialized
    ? "使用独立的管理员账号登录。"
    : "首次运行，请使用 local_server/data/admin/setup-key.txt 中的密钥。";
  $("setup-label").hidden = state.initialized;
  $("setup-key").required = !state.initialized;
  $("password").minLength = state.initialized ? 1 : 12;
  $("password").autocomplete = state.initialized
    ? "current-password"
    : "new-password";
  $("auth-submit").textContent = state.initialized
    ? "登录后台"
    : "建立管理员并登录";
}

function showWorkspace() {
  $("auth").hidden = true;
  $("workspace").hidden = false;
  $("admin-name").textContent = state.admin.name;
  $("avatar").textContent = state.admin.name[0].toUpperCase();
  navigate(location.hash.slice(1) || "overview");
}

async function navigate(page) {
  state.page = pages[page] ? page : "overview";
  location.hash = state.page;
  document
    .querySelectorAll("[data-page]")
    .forEach((el) =>
      el.classList.toggle("active", el.dataset.page === state.page),
    );
  const [kicker, title, description] = pages[state.page];
  $("page-kicker").textContent = kicker;
  $("page-title").textContent = title;
  $("page-description").textContent = description;
  $("breadcrumb").textContent = "项目管理 / " + kicker;
  $("notice").hidden = true;
  $("page-actions").innerHTML = "";
  $("page-content").innerHTML = '<div class="loading">正在读取本机状态…</div>';
  await render();
}

function servicesTable(rows, compact = false) {
  if (!rows.length) return empty("当前没有运行中的游戏服务");
  return table(
    [
      "服务 / 端口",
      "状态",
      ...(compact ? [] : ["启动时间", "内存"]),
      "连接",
      "操作",
    ],
    rows.map(
      (r) =>
        '<tr><td class="highlight">' +
        escape(r.kind) +
        '<span class="sub mono">127.0.0.1:' +
        r.port +
        " · PID " +
        r.pid +
        "</span></td>" +
        "<td>" +
        pill(
          r.status === "running" ? "运行中" : "启动中",
          r.status === "running" ? "" : "warn",
        ) +
        "</td>" +
        (compact
          ? ""
          : "<td>" +
            time(r.created) +
            '</td><td class="mono">' +
            size(r.memory) +
            "</td>") +
        "<td>" +
        (r.mumu ? pill("MuMu 当前连接") : '<span class="muted">—</span>') +
        "</td>" +
        "<td>" +
        button(
          "停止",
          "stop",
          'data-id="' + r.id + '" data-port="' + r.port + '"',
        ) +
        "</td></tr>",
    ),
  );
}

function versions(data, mumu) {
  return [
    [
      "AND",
      "Android",
      data.android.label,
      mumu.original_apk_verified ? "APK 校验一致" : "待设备校验",
      mumu.original_apk_verified ? "" : "neutral",
    ],
    ["iOS", "iOS", data.ios.label, "待验证", "neutral"],
    ["WEB", "Web", data.web.label, "部分可用", "warn"],
  ]
    .map(
      ([short, name, desc, status, style]) =>
        '<div class="version-row"><span class="platform">' +
        short +
        "</span><div><h3>" +
        name +
        "</h3><p>" +
        escape(desc) +
        "</p></div>" +
        pill(status, style) +
        "</div>",
    )
    .join("");
}

async function overview() {
  const d = state.overview;
  const stat = (label, value, unit, footer) =>
    '<div class="stat"><div class="stat-label">' +
    label +
    '</div><div class="stat-value">' +
    value +
    "<small>" +
    unit +
    '</small></div><div class="stat-foot">' +
    footer +
    "</div></div>";
  $("page-actions").innerHTML = button("备份当前存档", "backup", "", "primary");
  $("page-content").innerHTML =
    '<div class="stats">' +
    stat("运行中的游戏实例", d.instance_count, "个", "本机进程实时读取") +
    stat("当前逻辑区服", 1, "个", "<span>贤良测试服</span> · 分服功能待实现") +
    stat(
      "注册账号 / 角色",
      d.accounts + "<small>/</small>" + d.roles,
      "",
      "共用当前游戏存档",
    ) +
    stat("已归档存档", d.backups, "份", "在线备份 · 完整性核对") +
    "</div>" +
    '<div class="grid-main"><div>' +
    panel(
      "游戏服务",
      servicesTable(d.instances, true),
      button("查看全部 ↗", "page", 'data-page-target="services"'),
      "多个实例可能读取同一份存档",
    ) +
    panel(
      "当前环境",
      '<div class="panel-body"><div class="info-row"><span>服务代码</span><strong class="mono">' +
        escape(d.revision) +
        "</strong></div>" +
        '<div class="info-row"><span>游戏存档</span><strong class="path">' +
        escape(d.database) +
        "</strong></div>" +
        '<div class="info-row"><span>MuMu 连接</span><strong>' +
        escape(d.mumu.message) +
        "</strong></div>" +
        '<div class="connection"><h3>' + escape(d.versions.native_update) + '</h3><p>' +
        (d.versions.audit ? '最近资源盘点可用 ' + d.versions.audit.available + ' 项，Android 主资源缺失 ' + d.versions.audit.android_astc_missing + ' 项。' : '恢复和资源盘点完成后在这里显示验收结果。') + '</p></div></div>',
    ) +
    "</div><div>" +
    panel(
      "三端版本",
      '<div class="panel-body">' + versions(d.versions, d.mumu) + "</div>",
    ) +
    panel(
      "部署连接",
      '<div class="panel-body"><div class="status-line"><span>本机部署</span>' +
        pill("已连接") +
        "</div>" +
        '<div class="status-line"><span>AMP API</span>' +
        pill(
          d.providers.amp.connected
            ? "已连接"
            : d.providers.amp.configured
              ? "待检查"
              : "待配置",
          "neutral",
        ) +
        "</div>" +
        '<div class="status-line"><span>AMP 单点登录</span>' +
        pill("待联调", "neutral") +
        "</div>" +
        '<div class="status-line"><span>Pterodactyl</span>' +
        pill("预留接口", "neutral") +
        "</div></div>",
      button("配置详情 ↗", "page", 'data-page-target="deployment"'),
    ) +
    "</div></div>";
  if (d.instance_count > 2)
    notice(
      "检测到 " +
        d.instance_count +
        " 个游戏进程。先核对 MuMu 当前连接和数据库路径，再停止不需要的测试实例。",
    );
}

async function services() {
  const d = state.overview;
  $("page-actions").innerHTML =
    '<div class="inline-buttons">' +
    d.templates
      .map((t) =>
        button(
          "启动" + t.name,
          "start",
          'data-template="' + t.id + '"',
          t.id === "cocos-native" ? "primary" : "",
        ),
      )
      .join("") +
    "</div>";
  $("page-content").innerHTML =
    panel(
      "本机运行实例",
      servicesTable(d.instances),
      pill(d.instances.length + " 个实例", "neutral"),
    ) +
    panel(
      "当前游戏存档",
      '<div class="panel-body"><p class="path">' +
        escape(d.database) +
        '</p><p class="subtitle">启动模板会检查已有服务和端口占用。停止服务会断开该实例中的玩家连接。重启时请先停止对应实例，再使用同一模板启动。</p></div>',
    ) +
    '<p class="bottom-note">后台仅管理本项目 server.py 进程。新启动服务的日志会自动归档，原有进程不会在读取页面时被停止。</p>';
}

async function players(query = "") {
  const d = await api("players?q=" + encodeURIComponent(query));
  $("page-content").innerHTML =
    '<form id="player-search" class="toolbar"><div class="search"><input id="player-query" aria-label="搜索账号或角色" placeholder="搜索账号或角色名" value="' +
    escape(query) +
    '"><button type="submit">搜索</button></div><span class="subtitle">最近进图时间以存档记录为准</span></form>' +
    panel(
      "账号",
      d.accounts.length
        ? table(
            ["账号", "角色数量", "最近进图"],
            d.accounts.map(
              (a) =>
                '<tr><td class="mono">' +
                escape(a.name) +
                "</td><td>" +
                a.role_count +
                "</td><td>" +
                enteredTime(a.last_entered) +
                "</td></tr>",
            ),
          )
        : empty("没有匹配的注册账号"),
    ) +
    panel(
      "角色存档",
      d.roles.length
        ? table(
            ["角色", "所属账号", "等级 / 职业", "坐标", "最近进图"],
            d.roles.map(
              (r) =>
                "<tr><td>" +
                escape(r.name) +
                '<span class="sub">角色 ID ' +
                r.id +
                '</span></td><td class="mono">' +
                escape(r.account) +
                "</td><td>" +
                r.level +
                " 级 · 职业 " +
                r.career +
                '</td><td class="mono">' +
                (r.x ?? "—") +
                ", " +
                (r.y ?? "—") +
                "</td><td>" +
                enteredTime(r.entered) +
                "</td></tr>",
            ),
          )
        : empty("没有匹配的角色"),
    );
  $("player-search").onsubmit = (event) => {
    event.preventDefault();
    players($("player-query").value).catch((e) => notice(e.message));
  };
}

async function realms() {
  $("page-content").innerHTML =
    panel(
      "已验证的测试环境",
      table(
        ["逻辑服号", "名称", "数据范围", "开服调度"],
        [
          '<tr><td class="mono">1</td><td>贤良测试服</td><td>当前 world.sqlite3 存档</td><td>' +
            pill("尚未开启", "neutral") +
            "</td></tr>",
        ],
      ),
    ) +
    '<div class="three-columns">' +
    panel(
      "自动开新区",
      '<div class="panel-body"><h2>每 2 小时</h2><p class="subtitle">全天持续执行时每天新增 12 个逻辑区服。后续需实现区服目录、任务持久化、重试去重和上线前检查。</p></div>',
      pill("待实现", "warn"),
    ) +
    panel(
      "三端共用账号",
      '<div class="panel-body"><h2>一个账号，多服角色</h2><p class="subtitle">Android、iOS、Web 使用同一套账号与规则。角色归属、原服号与当前世界分别保存。</p></div>',
      pill("规划中", "neutral"),
    ) +
    panel(
      "合服流程",
      '<div class="panel-body"><h2>演练后执行</h2><p class="subtitle">备份、核对 ID 和名称冲突、处理活动与奖励、切换路由并保留原服入口。合服执行尚未开放。</p></div>',
      pill("待实现", "warn"),
    ) +
    "</div>";
}

async function backups() {
  const d = await api("backups");
  $("page-actions").innerHTML = button("创建存档备份", "backup", "", "primary");
  $("page-content").innerHTML =
    panel(
      "存档归档",
      d.backups.length
        ? table(
            ["文件", "生成时间", "大小"],
            d.backups.map(
              (b) =>
                '<tr><td class="mono">' +
                escape(b.name) +
                "</td><td>" +
                time(b.created) +
                '</td><td class="mono">' +
                size(b.size) +
                "</td></tr>",
            ),
          )
        : empty("还没有后台创建的备份。点击右上角创建第一份存档。"),
    ) +
    '<p class="bottom-note">备份保存在 local_server/data/backups。每份备份完成后执行 SQLite quick_check，结果见操作记录。恢复功能待实现。</p>';
}

async function logs() {
  const [output, history] = await Promise.all([api("logs"), api("operations")]);
  $("page-content").innerHTML =
    panel(
      "服务输出",
      '<div class="panel-body"><select id="log-select" aria-label="日志文件">' +
        output.files.map((f) => "<option>" + escape(f) + "</option>").join("") +
        '</select><div class="subtitle">仅展示后台启动服务产生的日志，最多读取末尾 64 KB。</div><br><pre id="log-text" class="code-block">' +
        escape(output.text) +
        "</pre></div>",
    ) +
    panel(
      "管理操作",
      history.operations.length
        ? table(
            ["时间", "管理员", "操作", "目标", "结果"],
            history.operations.map(
              (o) =>
                "<tr><td>" +
                time(o.created) +
                "</td><td>" +
                escape(o.actor) +
                '</td><td class="mono">' +
                escape(o.action) +
                '</td><td class="mono">' +
                escape(o.target) +
                "</td><td>" +
                pill(
                  {
                    done: "已完成",
                    failed: "失败",
                    running: "执行中",
                    unknown: "待核实",
                  }[o.status] || o.status,
                  o.status === "done"
                    ? ""
                    : o.status === "failed"
                      ? "red"
                      : "warn",
                ) +
                '<span class="sub">' +
                escape(o.result.message || "") +
                "</span></td></tr>",
            ),
          )
        : empty("操作记录将在执行备份、启动和停止等操作后显示"),
    );
  $("log-select").hidden = !output.files.length;
  $("log-select").onchange = async () => {
    try {
      $("log-text").textContent = (
        await api("logs?name=" + encodeURIComponent($("log-select").value))
      ).text;
    } catch (e) {
      notice(e.message);
    }
  };
}

async function deployment() {
  const d = state.overview;
  $("page-content").innerHTML =
    panel(
      "本机部署",
      '<div class="panel-body provider"><p>管理当前 Windows 项目中的游戏进程，核对端口、数据库和启动身份。SQLite 备份和操作记录由项目后台处理。</p><div class="inline-buttons">' +
        button("查看服务实例", "page", 'data-page-target="services"') +
        "</div></div>",
      pill("已连接"),
    ) +
    panel(
      "AMP API",
      '<div class="panel-body provider"><p>项目后台通过服务端适配器调用 AMP。配置文件保存在 local_server/data/admin/amp.json，使用 --amp-config 参数启动后台。凭据由服务端持有。</p>' +
        '<pre class="code-block">{\n  "url": "http://127.0.0.1:8080",\n  "username": "专用管理账号",\n  "password": "对应的管理密码"\n}</pre>' +
        "<p>支持已有实例查询、启停、重启和控制台接口。实际接口格式需在安装 AMP 后联调。</p>" +
        '<div class="inline-buttons">' +
        button("检查 AMP 连接", "amp-check", "", "primary") +
        '</div><div id="amp-result"></div></div>',
      pill(d.providers.amp.configured ? "已配置，待检查" : "尚未配置", "warn"),
    ) +
    panel(
      "统一登录 / OIDC",
      '<div class="panel-body provider"><p>当前使用项目管理员登录。接入 AMP 完整界面时，计划让项目后台与 AMP 使用同一个 OIDC 身份提供者，并按安装版本配置角色映射、退出及会话策略。</p><p class="subtitle">当前尚未安装 AMP，也尚未配置 OIDC。玩家公共测试账号用于游戏登录。</p></div>',
      pill("待联调", "neutral"),
    ) +
    panel(
      "Pterodactyl 部署适配",
      '<div class="panel-body provider"><p>部署操作通过独立接口承接实例查询、启停和日志。后续增加 Pterodactyl 实现，由项目后台保留区服目录、自动开服与合服业务。</p></div>',
      pill("预留边界", "neutral"),
    );
}

async function render() {
  try {
    if (
      !state.overview ||
      ["overview", "services", "deployment"].includes(state.page)
    ) {
      state.overview = await api("overview");
      $("sidebar-revision").textContent =
        "本地工作区 · " + state.overview.revision;
      $("nav-count").textContent = state.overview.instance_count;
    }
    await {
      overview,
      services,
      players,
      realms,
      backups,
      logs,
      deployment,
      notes: async () => {
        const data = await api("notes");
        $("page-content").innerHTML = panel(
          "开发笔记.md",
          '<div class="panel-body"><pre class="note-text">' +
            escape(data.text) +
            "</pre></div>",
        );
      },
    }[state.page]();
    $("refresh-time").textContent =
      "更新于 " + new Date().toLocaleTimeString("zh-CN", { hour12: false });
  } catch (error) {
    $("page-content").innerHTML = empty(error.message);
    notice(error.message);
  }
}

async function confirmStop(port) {
  $("confirm-title").textContent = "停止端口 " + port + " 的服务？";
  $("confirm-description").textContent =
    "该实例中的玩家会断开连接。请确认已经核对 MuMu 连接目标和实例信息。";
  const dialog = $("confirm-dialog");
  dialog.returnValue = "cancel";
  dialog.showModal();
  return new Promise((resolve) =>
    dialog.addEventListener(
      "close",
      () => resolve(dialog.returnValue === "confirm"),
      { once: true },
    ),
  );
}

async function perform(path, message) {
  const request_id = crypto.randomUUID();
  const data = await api(path, {
    method: "POST",
    body: JSON.stringify({ request_id }),
  });
  await render();
  notice(data.message || message, true);
}

document.addEventListener("click", async (event) => {
  const item = event.target.closest("[data-page]");
  if (item) {
    await navigate(item.dataset.page);
    return;
  }
  const control = event.target.closest("[data-action]");
  if (!control || control.disabled) return;
  const action = control.dataset.action;
  if (action === "page") {
    await navigate(control.dataset.pageTarget);
    return;
  }
  if (action === "stop" && !(await confirmStop(control.dataset.port))) return;
  control.disabled = true;
  try {
    if (action === "backup") await perform("backups", "存档备份完成");
    if (action === "start")
      await perform(
        "local/templates/" + control.dataset.template + "/start",
        "服务已启动",
      );
    if (action === "stop")
      await perform(
        "local/instances/" + control.dataset.id + "/stop",
        "服务已停止",
      );
    if (action === "amp-check") {
      const data = await api("amp/instances");
      if (!data.configured) {
        notice("AMP 尚未配置，请安装后通过服务端配置文件接入。");
        return;
      }
      $("amp-result").innerHTML = data.instances.length
        ? table(
            ["实例", "管理实例状态", "游戏操作"],
            data.instances.map(
              (r) =>
                "<tr><td>" +
                escape(r.name) +
                "</td><td>" +
                pill(
                  r.running ? "已就绪" : "已停止",
                  r.running ? "" : "neutral",
                ) +
                '</td><td class="row-actions">' +
                ["start", "stop", "restart", "logs"]
                  .map((a) =>
                    button(
                      {
                        start: "启动",
                        stop: "停止",
                        restart: "重启",
                        logs: "日志",
                      }[a],
                      "amp-" + a,
                      'data-id="' + escape(r.id) + '"',
                    ),
                  )
                  .join("") +
                "</td></tr>",
            ),
          )
        : empty("AMP 已连接，尚无可见实例");
    }
    if (action.startsWith("amp-") && action !== "amp-check") {
      const kind = action.slice(4);
      if (kind === "logs") {
        const data = await api(
          "amp/instances/" + encodeURIComponent(control.dataset.id) + "/logs",
        );
        const pre = document.createElement("pre");
        pre.className = "code-block";
        pre.textContent = JSON.stringify(data.result, null, 2);
        $("amp-result").append(pre);
      } else {
        if (
          (kind === "stop" || kind === "restart") &&
          !window.confirm(
            "确认对所选 AMP 实例执行" +
              (kind === "stop" ? "停止" : "重启") +
              "？",
          )
        )
          return;
        await perform(
          "amp/instances/" +
            encodeURIComponent(control.dataset.id) +
            "/" +
            kind,
          "AMP 已接收操作",
        );
      }
    }
  } catch (error) {
    notice(error.message);
  } finally {
    control.disabled = false;
  }
});

$("auth-form").onsubmit = async (event) => {
  event.preventDefault();
  $("auth-submit").disabled = true;
  $("auth-error").textContent = "";
  try {
    const data = await api(state.initialized ? "login" : "setup", {
      method: "POST",
      body: JSON.stringify({
        name: $("username").value,
        password: $("password").value,
        setup_key: $("setup-key").value,
      }),
    });
    $("password").value = "";
    $("setup-key").value = "";
    state.admin = data.admin;
    state.initialized = true;
    showWorkspace();
  } catch (error) {
    $("auth-error").textContent = error.message;
  } finally {
    $("auth-submit").disabled = false;
  }
};
$("logout").onclick = async () => {
  try {
    await api("logout", { method: "POST", body: "{}" });
    state.admin = null;
    showAuth();
  } catch (e) {
    notice(e.message);
  }
};
$("refresh").onclick = async () => {
  if (state.refreshing) return;
  state.refreshing = true;
  $("refresh").disabled = true;
  try {
    await render();
  } finally {
    state.refreshing = false;
    $("refresh").disabled = false;
  }
};
window.addEventListener("hashchange", () => {
  const page = location.hash.slice(1);
  if (state.admin && page !== state.page) navigate(page);
});
api("session")
  .then((data) => {
    state.initialized = data.initialized;
    state.admin = data.admin;
    if (state.admin) showWorkspace();
    else showAuth();
  })
  .catch((error) => {
    showAuth();
    $("auth-error").textContent = error.message;
  });
