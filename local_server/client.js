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
  const list = state.bag.map(item => item.name + "　× " + item.amount).join("\n");
  openPanel("行囊",list || "行囊暂无物品。完成「初临玛法」可领取见面礼。");
}

async function talk() {
  if (!state || walking || byId("panel").open) return;
  try {
    if (Math.max(Math.abs(state.x-state.npc.x), Math.abs(state.y-state.npc.y)) > 1) {
      if (!await moveTo(state.npc.x, state.npc.y)) return;
    }
    state = await play("talk", {});
    if (state.task.done) {
      openPanel(state.npc.name, "见面礼已收好。愿你在比奇一切顺利。", "打开行囊", bag);
    } else {
      openPanel(state.npc.name, state.task.dialog, "领取见面礼", async () => {
        state = await play("claim", {});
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
  for (const role of myRoles) {
    const button = document.createElement("button");
    button.type = "button";
    button.textContent = role.name + " · " + jobs[role.career] + "  /  进入 ›";
    button.onclick = () => action(async () => enter((await login(role.playerId)).sReturn));
    byId("roles").append(button);
  }
  byId("world").hidden = true;
  renderer?.hide();
  state = null;
  byId("login").hidden = false;
  byId("controls").hidden = false;
  status(myRoles.length ? "选择角色，或创建一名新角色" : "创建你的玛法角色");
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
  await listRoles();
}

window.addEventListener("DOMContentLoaded", () => {
  byId("back").onclick = () => {
    if (walking) return;
    if (!session) { location.reload(); return; }
    action(listRoles);
  };
  byId("bag").onclick = bag;
  byId("mission").onclick = () => state.task.done ? bag() : talk();
  byId("closePanel").onclick = () => byId("panel").close();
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
        name: byId("name").value.trim(), career: Number(byId("career").value),
        sex: Number(byId("sex").value), gateIp: "", loginIp: user.client_ip,
        osCode: 0, mac: "", platform: "local", inviteCode: "", oldServerInviteCode: ""
      });
      byId("name").value = "";
      await enter(sReturn);
    });
  };
  action(start);
});
