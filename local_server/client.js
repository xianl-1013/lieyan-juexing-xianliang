"use strict";

// Register only the serializer and RPC modules selected by server.py.
const modules = {
  cc: {
    cclegacy: { _RF: {push() {}, pop() {}} },
    error(message) { throw new Error(message); }
  }
};
window.System = {
  register(path, dependencies, declare) {
    const exports = {};
    const definition = declare((key, value) => {
      if (typeof key === "string") exports[key] = value;
      else Object.assign(exports, key);
      return value;
    });
    definition.setters.forEach((set, i) => set(modules[dependencies[i]] ?? {}));
    definition.execute();
    modules["./" + path.split("/").pop()] = exports;
  }
};

const byId = id => document.getElementById(id);
const jobs = ["", "战士", "法师", "道士"];
let version, user, server, socket, Stream, outgoing;
let serial = 1001;
const pending = new Map();
let session, state, renderer, walking = false;
let selectedRole, career = 1, sex = 1;

function entryPage(page) {
  byId("login").dataset.page = page;
  status("");
}

function preview() {
  byId("createIdle").src = "/art/ui/idle-" + career + "-" + sex + ".webp";
  byId("create").style.backgroundImage = "url(/art/ui/create-" + career + "-" + sex + ".webp)";
}

function selectionKey(parent, label, left, top, width, height, select) {
  const button = document.createElement("button");
  button.type = "button";
  button.className = "hit";
  button.setAttribute("aria-label", label);
  Object.assign(button.style, {left, top, width, height});
  button.onclick = () => { select(); preview(); };
  byId(parent).append(button);
}

function status(text, failed = false) {
  byId("status").textContent = text;
  byId("status").classList.toggle("failed", failed);
}

function finish(id) {
  const call = pending.get(id);
  if (!call) throw new Error("未匹配到请求编号");
  clearTimeout(call.timer);
  pending.delete(id);
  return call;
}

function connect() {
  Stream = modules["./NetMemoryStream.ts"].NetMemoryStream;
  outgoing = new Stream(0);
  const reader = new modules["./NetMessageReader.ts"].NetMessageReader({
    onMessageInvoke(input, code, id) {
      const call = finish(id);
      if (code === 0) call.success(input);
      else call.fail(input.readString(), input.readInt32());
      if (input.bytesAvailable !== 0) throw new Error("回包仍有未读字段");
    }
  });
  window.NetManager_getSendstream = () => outgoing;
  window.NetManager_netSend = (group, name, success, fail) => {
    const packet = new Stream(0);
    const id = serial++;
    packet.writeInt32(id);
    packet.writeString(group + "." + name);
    packet.writeArrayBuffer(outgoing.buffer);
    outgoing.clear();
    if (socket.readyState !== WebSocket.OPEN) {
      fail("连接已断开", 1);
      return;
    }
    const timer = setTimeout(() => finish(id).fail("本地服务响应超时", 1), 8000);
    pending.set(id, {success, fail, timer});
    socket.send(packet.buffer);
  };
  return new Promise((resolve, reject) => {
    socket = new WebSocket("ws://" + server.ip + "/rpc");
    socket.binaryType = "arraybuffer";
    socket.onopen = () => resolve();
    socket.onmessage = ({data}) => {
      if (typeof data === "string") session = JSON.parse(data).session;
      else reader.process(data);
    };
    socket.onerror = () => reject(new Error("本地网关连接失败"));
    socket.onclose = () => {
      session = null;
      for (const id of pending.keys()) finish(id).fail("连接已断开", 1);
      status("连接已断开，请重新进入游戏", true);
      if (state) notify("连接已断开，请返回选角后重新进入");
      byId("controls").disabled = true;
    };
  });
}

async function rpc(group, name, ...params) {
  const invoke = modules["./" + group + ".ts"]["Message_Net_" + group + "_" + name];
  const result = await invoke(...params, null, message => status(message, true));
  if (result?.err) throw new Error(result.err.what);
  return result;
}

function login(playerId) {
  return rpc("ILogin", "login", {
    username: user.user_id, playerId, gateIp: "", codeVersion: version.code_version,
    loginIp: user.client_ip, phoneSign: "", platform: "local", issmStatus: 0, inviteCode: ""
  });
}

async function enter(role) {
  const {loginGameReturn: data} = await rpc("ILoginGame", "loginGame", role.playerId,
    user.user_id, role.name, role.sessionKey.id, role.sessionKey.key,
    version.code_version, user.client_ip, "{}");
  state = await play("state");
  if (state.mapId !== data.pos.map || data.player.playerId !== role.playerId ||
      state.x !== data.pos.x || state.y !== data.pos.y) {
    throw new Error("地图或角色与服务器存档不一致");
  }
  if (!renderer) {
    renderer = new GameScene(byId("canvas"), (x,y) => moveTo(x,y), talk);
    await renderer.init();
  }
  byId("login").hidden = true;
  byId("controls").hidden = true;
  byId("world").hidden = false;
  renderer.show(state);
  drawHud();
  notify("已进入" + state.mapName + " · 点击地面移动");
}

async function play(op, body) {
  const headers = {Authorization: "Bearer " + session};
  if (body) headers["Content-Type"] = "application/json";
  const res = await fetch("/play/" + op, {method: body ? "POST" : "GET",
    headers, body: body ? JSON.stringify(body) : undefined});
  if (res.status === 401) throw new Error("请重新进入角色");
  const value = await res.json();
  if (!res.ok) throw new Error(value.error || "请求失败");
  return value;
}

function drawHud() {
  byId("character").textContent = state.name;
  byId("careerLabel").textContent = jobs[state.career] + " · 等级 " + state.level;
  byId("scene").textContent = state.mapName;
  byId("position").textContent = state.x + "，" + state.y;
  byId("task").textContent = state.task.name;
  byId("npc").textContent = state.task.done ? "已完成 · 查看背包" : "前往迎新使者 ›";
}

let toastTimer;
function notify(message) {
  clearTimeout(toastTimer);
  byId("toast").textContent = message;
  byId("toast").hidden = false;
  toastTimer = setTimeout(() => byId("toast").hidden = true, 2800);
}

async function moveTo(x,y) {
  if (walking || !state || byId("panel").open) return false;
  walking = true;
  try {
    const step = await play("move", {x,y});
    await renderer.walk(step.path);
    state.x = step.x;
    state.y = step.y;
    renderer.show(state);
    drawHud();
    return true;
  } catch (err) {
    notify(err.message);
    return false;
  } finally { walking = false; }
}

function openPanel(title, text, label, callback) {
  byId("bagItems").replaceChildren();
  byId("panelTitle").textContent = title;
  byId("panelText").textContent = text;
  const button = byId("panelAction");
  button.hidden = !callback;
  button.textContent = label;
  button.disabled = false;
  button.onclick = async () => {
    button.disabled = true;
    try { await callback(); } catch(err) { notify(err.message); }
    finally {button.disabled = false;}
  };
  if (!byId("panel").open) byId("panel").showModal();
}

function bag() {
  if (!state || walking) return;
  openPanel("行囊", state.bag.length ? "" : "行囊暂无物品。");
  for (const item of state.bag) {
    const button = document.createElement("button");
    button.type = "button";
    button.textContent = item.name + " × " + item.amount;
    if (["huichengshi", "suijishi", "20500001", "20500006", "20500011"].includes(item.icon)) {
      const icon = document.createElement("img");
      icon.alt = "";
      icon.src = "/art/ui/" + item.icon + ".png";
      button.prepend(icon);
    }
    button.onclick = () => openPanel(item.name, item.description, "使用一个", item.usable && (async () => {
      walking = true;
      byId("closePanel").disabled = true;
      try {
        state = await play("use-item", {item: item.id, expectedAmount: item.amount});
        renderer.show(state);
        drawHud();
        byId("panel").close();
        notify("已使用" + item.name + " · " + state.mapName + "（" + state.x + "，" + state.y + "）");
      } catch (err) {
        state = await play("state");
        renderer.show(state);
        drawHud();
        walking = false;
        bag();
        throw err;
      } finally {
        walking = false;
        byId("closePanel").disabled = false;
      }
    }));
    byId("bagItems").append(button);
  }
}

async function talk() {
  if (!state || walking || byId("panel").open) return;
  try {
    if (Math.max(Math.abs(state.x-state.npc.x), Math.abs(state.y-state.npc.y)) > 1) {
      if (!await moveTo(state.npc.x, state.npc.y)) return;
    }
    state = await play("talk", {});
    if (state.task.done) {
      openPanel(state.npc.name, "职业技能书已经发放，可以在行囊中查看。", "打开行囊", bag);
    } else {
      const taskId = state.task.id;
      const label = taskId === 1000 ? "领取见面礼" : "领取职业技能书";
      openPanel(state.npc.name, state.task.dialog, label, async () => {
        state = await play("claim", {taskId});
        byId("panel").close();
        drawHud();
        renderer.show(state);
        bag();
      });
    }
  } catch (err) { notify(err.message); }
}

async function action(fn) {
  byId("controls").disabled = true;
  byId("back").disabled = true;
  try {
    await fn();
  } catch (err) {
    status(err.message, true);
  } finally {
    byId("controls").disabled = socket?.readyState !== WebSocket.OPEN;
    byId("back").disabled = false;
  }
}

async function listRoles() {
  const {myRoles} = await login(0);
  byId("roles").replaceChildren();
  selectedRole = null;
  for (const role of myRoles) {
    const button = document.createElement("button");
    button.type = "button";
    button.textContent = role.name + " · " + jobs[role.career] + " " + role.level + "级";
    button.onclick = () => {
      selectedRole = role;
      for (const other of byId("roles").children) other.setAttribute("aria-pressed", String(other === button));
      byId("portrait").style.backgroundSize = "100% 86.111%";
      byId("portrait").style.backgroundPosition = "top";
      byId("portrait").style.backgroundRepeat = "no-repeat";
      byId("portrait").style.backgroundImage = "url(/art/ui/idle-" + role.career + "-" + role.sex + ".webp)";
    };
    byId("roles").append(button);
    if (!selectedRole) button.onclick();
  }
  byId("world").hidden = true;
  renderer?.hide();
  state = null;
  byId("login").hidden = false;
  byId("controls").hidden = false;
  byId("enterRole").hidden = !selectedRole;
  byId("portrait").hidden = !selectedRole;
  entryPage("roles");
}

async function get(url) {
  const response = await fetch(url);
  if (!response.ok) throw new Error("资源读取失败 " + response.status);
  return response.json();
}

async function start() {
  const api = "/game.php/api/";
  version = (await get(api + "client/get_version")).data;
  const manifest = await get(version.res_url + "data/version.manifest");
  const resources = await get(version.res_url + "remote/bundle.manifest");
  const cfg = resources.bundles.find(item => item.bundle === "cfg");
  await get(version.res_url + "remote/cfg/cc.config." + cfg.ver + ".json");
  user = (await get(api + "login/" + version.login_api)).data;
  server = (await get(api + "client/get_server")).data.server_info;
  byId("version").textContent = "资源 " + manifest.version;
  await connect();
  setInterval(() => {
    if (socket.readyState === WebSocket.OPEN) {
      window.NetManager_netSend("IKeepActive", "keepActive", () => {
        byId("heartbeat").textContent = "心跳正常";
      }, message => status(message, true));
    }
  }, 3000);
  byId("serverChoice").querySelector("b").textContent = server.server_name;
  entryPage("server");
}

window.addEventListener("DOMContentLoaded", () => {
  entryPage("account");
  const signIn = byId("signIn");
  const name = byId("accountName"), password = byId("accountPassword");
  name.value = localStorage.getItem("profileName") || "local_test";
  async function authenticate(mode) {
    byId("controls").disabled = true;
    try {
      const response = await fetch("/account", {method:"POST", headers:{"Content-Type":"application/json"},
        body:JSON.stringify({mode, name:name.value, password:password.value})});
      if (!response.ok) {
        const error = await response.json().catch(() => ({}));
        throw new Error(error.error || "请确认电脑已启动 1.3 版本地服务");
      }
      const profile = await response.json();
      localStorage.setItem("profileName", profile.name);
      password.value = "";
      await start();
    } catch (err) {
      status("连接本地服务失败：" + err.message, true);
    } finally { byId("controls").disabled = false; }
  }
  signIn.onclick = () => authenticate(name.value.trim() === "local_test" && !password.value ? "guest" : "login");
  byId("registerLocal").onclick = () => authenticate("register");
  byId("switchAccount").onclick = () => {
    name.value = "";
    password.value = "";
    name.focus();
    openPanel("切换本地账号", "关闭后可输入新版账号，或直接进入以前的本地测试存档。", "进入旧存档", async () => {
      byId("panel").close();
      name.value = "local_test";
      await authenticate("guest");
    });
  };
  byId("exitLogin").onclick = () => openPanel("退出游戏", "结束本次本地游戏会话？", "退出", () => {
    if (/; wv\)/.test(navigator.userAgent)) location.href = "lyjx-local://exit";
    else location.reload();
  });
  byId("switchServerAccount").onclick = () => location.reload();
  byId("bulletin").onclick = () => openPanel("公告", "本地测试服已开放。");
  byId("serverChoice").onclick = () => openPanel("选择服务器", server.server_name, "选择此服", () => byId("panel").close());
  byId("enterServer").onclick = () => action(listRoles);
  byId("enterRole").onclick = () => action(async () => enter((await login(selectedRole.playerId)).sReturn));
  byId("newRole").onclick = () => { preview(); entryPage("create"); };
  byId("entryBack").onclick = () => entryPage(byId("login").dataset.page === "create" ? "roles" : "server");
  jobs.slice(1).forEach((label, i) => selectionKey("careerKeys", label, "6%", (20 + i*22) + "%", "20%", "15%", () => {career = i+1;}));
  ["男","女"].forEach((label,i) => selectionKey("sexKeys", label, (81+i*7) + "%", "62%", "6%", "12%", () => {sex=i+1;}));
  byId("rollName").onclick = () => { byId("name").value = jobs[career] + Math.floor(10000+Math.random()*90000); };
  byId("back").onclick = () => {
    if (walking) return;
    if (!session) { location.reload(); return; }
    action(listRoles);
  };
  byId("bag").onclick = bag;
  byId("mission").onclick = () => state.task.done ? bag() : talk();
  byId("closePanel").onclick = () => byId("panel").close();
  byId("panel").oncancel = event => { if (walking) event.preventDefault(); };
  const directions = {ArrowUp:[0,-1],ArrowDown:[0,1],ArrowLeft:[-1,0],ArrowRight:[1,0],
    w:[0,-1],s:[0,1],a:[-1,0],d:[1,0]};
  document.addEventListener("keydown", event => {
    const dir = directions[event.key];
    if (state && dir && !byId("panel").open) {
      event.preventDefault();
      moveTo(state.x + dir[0], state.y + dir[1]);
    }
  });
  byId("create").onsubmit = event => {
    event.preventDefault();
    action(async () => {
      await rpc("ILogin", "enterCreateRoleScene", "local", new Map([["server_id", "1"]]));
      const {sReturn} = await rpc("ILogin", "createFirstRole", {
        name: byId("name").value.trim(), career, sex, gateIp: "", loginIp: user.client_ip,
        osCode: 0, mac: "", platform: "local", inviteCode: "", oldServerInviteCode: ""
      });
      byId("name").value = "";
      await enter(sReturn);
    });
  };
  byId("retry").onclick = () => location.reload();
});
