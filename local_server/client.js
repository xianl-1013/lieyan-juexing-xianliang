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
let session, state, renderer, travel, walking = false;
let selectedRole, career = 1, sex = 1;
let chatTimer, chatView = 0;
let progressTimer, gainTimer, lastAwarded;
let writingState = 0, stateRevision = 0;
const stateWrites = new Set(["talk","claim","claim-gift","first-egg","heal","visit-npc","use-item","transfer","settings","skill-slots"]);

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
      stopProgress();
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
    renderer = new GameScene(byId("canvas"), (x,y) => {
      if (state.settings[602]) moveTo(x,y);
    }, id => id === state.npc.id ? talk() : visitNpc(id));
    await renderer.init();
  }
  byId("login").hidden = true;
  byId("controls").hidden = true;
  byId("world").hidden = false;
  renderer.show(state);
  stopProgress();
  drawHud();
  const ticket = session;
  let loading = false;
  progressTimer = setInterval(async () => {
    if (loading || writingState || !state || session !== ticket) return;
    const before = state, revision = stateRevision;
    loading = true;
    try {
      const fresh = await play("state");
      if (session !== ticket || state !== before || revision !== stateRevision || fresh.playerId !== state.playerId) return;
      for (const key of ["level","careerLevel","experience","nextLevelExperience","experienceAwarded",
                         "maxLevel","attributes","life","maxLife","mag","maxMag","eMoney"]) {
        if (key in fresh) state[key] = fresh[key];
      }
      drawHud();
    } catch { /* Retry transient failures on the next tick. */ }
    finally { loading = false; }
  }, 1000);
  notify("已进入" + state.mapName + " · 点击地面移动");
}

function stopProgress() {
  clearInterval(progressTimer);
  clearTimeout(gainTimer);
  lastAwarded = undefined;
  byId("experienceGain").hidden = true;
}

async function play(op, body) {
  const headers = {Authorization: "Bearer " + session};
  if (body) headers["Content-Type"] = "application/json";
  const writes = stateWrites.has(op);
  if (writes) { writingState++; stateRevision++; }
  try {
    const res = await fetch("/play/" + op, {method: body ? "POST" : "GET",
      headers, body: body ? JSON.stringify(body) : undefined});
    if (res.status === 401) throw new Error("请重新进入角色");
    const value = await res.json();
    if (!res.ok) throw new Error(value.error || "请求失败");
    return value;
  } finally { if (writes) writingState--; }
}

function roleProgress(role) {
  return role.careerLevel + "转 " + role.level + "级";
}

function experienceLabel() {
  if (state.experience == null) return "";
  return "经验 " + state.experience + (state.nextLevelExperience > 0 ? "/" + state.nextLevelExperience : "") +
    (state.level === state.maxLevel ? " · 满级" : "");
}

function drawHud() {
  byId("character").textContent = state.name;
  byId("careerLabel").textContent = jobs[state.career] + " · " + roleProgress(state);
  byId("experience").textContent = experienceLabel();
  if (lastAwarded != null && state.experienceAwarded > lastAwarded) {
    const gain = byId("experienceGain");
    gain.textContent = "经验 +" + (state.experienceAwarded - lastAwarded);
    gain.hidden = false;
    clearTimeout(gainTimer);
    gainTimer = setTimeout(() => gain.hidden = true, 2800);
  }
  lastAwarded = state.experienceAwarded;
  if (byId("panel").open && byId("panel").classList.contains("characterInfo")) {
    byId("panelText").textContent = profileText();
  }
  for (const [id, icon] of [["returnStone","huichengshi"],["randomStone","suijishi"]]) {
    const stone = state.bag.find(item => item.icon === icon && item.usable);
    const button = byId(id);
    button.hidden = !stone;
    if (stone) button.querySelector("small").textContent = stone.amount;
  }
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

async function moveTo(x,y,npcId,clock = {}) {
  if (walking || !state || byId("panel").open) return false;
  walking = true;
  travel = {cancelled:false};
  try {
    const route = npcId == null ? await play("move", {x,y,preview:true})
      : await play("approach-npc",{npcId,preview:true});
    byId("stopWalk").hidden = route.path.length < 2;
    for (const [tx,ty] of route.path) {
      if (travel.cancelled) return false;
      const step = await play("move",{x:tx,y:ty});
      const now = performance.now(), stepMs = 233000 / state.speed;
      // Carry the route clock across tile acknowledgements and display frames.
      // Cap catch-up after a stall so resuming never skips a whole tile.
      const start = Math.max(clock.next ?? now, now - Math.min(60,stepMs/3));
      await renderer.walk(step.path,start);
      clock.next = start + step.path.length * stepMs;
      state.x = step.x;
      state.y = step.y;
      renderer.show(state);
      drawHud();
    }
    return !travel.cancelled;
  } catch (err) {
    notify(err.message);
    return false;
  } finally {
    travel = null;
    walking = false;
    byId("stopWalk").hidden = true;
  }
}

function openPanel(title, text, label, callback) {
  clearInterval(chatTimer);
  chatView++;
  byId("panel").classList.remove("inventory","region","chat","characterInfo");
  byId("chatArea").hidden = true;
  byId("regionMap").hidden = true;
  byId("bagTabs").hidden = byId("sortBag").hidden = byId("transferItem").hidden = true;
  byId("bagCapacity").textContent = "";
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

const bagTabs = [["全部",0],["特殊装备",2],["外形碎片",5],["战装戒指",1],["巅峰装备",4]];

function bag(filter = 0, sorted = false, stored = false) {
  if (!state || walking) return;
  openPanel(stored ? "仓库" : "背包", "");
  byId("panel").classList.add("inventory");
  const tabs = byId("bagTabs"), sort = byId("sortBag"), grid = byId("bagItems");
  tabs.hidden = sort.hidden = false;
  tabs.replaceChildren();
  for (const [name, type] of (stored ? [["背包",0]] : bagTabs)) {
    const tab = document.createElement("button");
    tab.textContent = name;
    tab.setAttribute("aria-pressed", String(!stored && type === filter));
    tab.onclick = () => bag(type, sorted);
    tabs.append(tab);
  }
  if (!stored) {
    const warehouse = document.createElement("button");
    warehouse.textContent = "仓库";
    warehouse.onclick = () => bag(0, false, true);
    tabs.append(warehouse);
  }
  const inventory = stored ? state.warehouse : state.bag;
  const capacity = stored ? state.warehouseCapacity : state.bagCapacity;
  const items = inventory.filter(item => !filter || item.bagType === filter);
  if (sorted) items.sort((a,b) => a.bagType - b.bagType || a.id - b.id);
  sort.onclick = () => { bag(filter, true, stored); byId("panelText").textContent = "已整理"; };
  byId("bagCapacity").textContent = (stored ? "仓库空间 " : "背包空间 ") + inventory.length + "/" + capacity;
  byId("panelText").textContent = items.length ? (stored ? "选择物品查看详情，双击可取出。" : "选择物品查看详情，双击可使用。") : "当前分类暂无物品";
  async function changeItem(item, transfer = false) {
    if (walking || (!transfer && (stored || !item.usable))) return;
    walking = true;
    byId("closePanel").disabled = true;
    byId("panel").inert = true;
    let message;
    try {
      if (transfer) {
        state = await play("transfer", {from:stored ? 2 : 0, to:stored ? 0 : 2,
          item:item.id, amount:item.amount, expectedAmount:item.amount});
        message = (stored ? "已取出" : "已存入") + item.name;
      } else {
        state = await play("use-item", {item:item.id, expectedAmount:item.amount});
        message = "已使用" + item.name;
      }
    } catch (err) {
      message = err.message;
      try { state = await play("state"); } catch (refreshError) { message += " · " + refreshError.message; }
    } finally {
      byId("panel").inert = false;
      walking = false;
      byId("closePanel").disabled = false;
    }
    renderer.show(state);
    drawHud();
    bag(filter, sorted, stored);
    byId("panelText").textContent = message;
  }
  for (const item of items) {
    const button = document.createElement("button");
    button.title = item.name;
    button.setAttribute("aria-label", item.name + " × " + item.amount);
    if (typeof item.icon === "string" && /^[A-Za-z0-9_-]+$/.test(item.icon)) {
      const icon = document.createElement("img");
      icon.alt = "";
      icon.onerror = () => icon.replaceWith(document.createTextNode(item.name));
      icon.src = "/art/ui/" + item.icon + ".png";
      button.append(icon);
    } else {
      button.textContent = item.name;
    }
    const count = document.createElement("small");
    count.textContent = item.amount;
    button.append(count);
    button.onclick = () => {
      for (const other of grid.querySelectorAll("button")) other.setAttribute("aria-pressed", String(other === button));
      byId("panelText").textContent = item.name + " × " + item.amount + " · " + item.description;
      const action = byId("panelAction");
      const transfer = byId("transferItem");
      transfer.hidden = false;
      transfer.textContent = stored ? "取出" : "存入仓库";
      transfer.onclick = () => changeItem(item, true);
      action.hidden = stored || !item.usable;
      action.textContent = "使用一个";
      action.onclick = () => changeItem(item);
    };
    button.ondblclick = () => changeItem(item, stored);
    grid.append(button);
  }
  // Empty slots scroll with occupied slots, just like the original bag.
  for (let i = items.length; i < capacity; i++) {
    const slot = document.createElement("span");
    slot.setAttribute("aria-hidden", "true");
    grid.append(slot);
  }
}

function skillPanel() {
  if (walking || !state) return;
  openPanel("技能", state.skills.length
    ? state.skills.map(skill => skill.name + "  " + skill.level + "级").join("\n")
    : "尚未学习技能，可在背包中使用本职业的技能书。");
  if (!state.skills.length) return;
  const choices = [];
  for (let i = 1; i <= 7; i++) {
    const select = document.createElement("select");
    select.setAttribute("aria-label","快捷栏 " + i);
    select.add(new Option("空",0));
    for (const skill of state.skills) select.add(new Option(skill.name,skill.id));
    select.value = state.skillSlots[i] || 0;
    select.onchange = () => {
      if (select.value !== "0") {
        for (const other of choices) if (other !== select && other.value === select.value) other.value = "0";
      }
    };
    const label = document.createElement("label");
    label.textContent = "快捷栏 " + i;
    label.append(select);
    byId("bagItems").append(label);
    choices.push(select);
  }
  const save = byId("panelAction");
  save.hidden = false;
  save.textContent = "保存快捷栏";
  save.onclick = async () => {
    save.disabled = true;
    const slots = Object.fromEntries(choices.map((select,i) => [i+1, Number(select.value)]));
    try {
      state = await play("skill-slots",{slots});
      skillPanel();
      byId("panelText").textContent = "快捷栏已保存";
    } catch (err) { byId("panelText").textContent = err.message; }
    finally { save.disabled = false; }
  };
}

function profileText() {
  const lines = [
    jobs[state.career] + " · " + roleProgress(state),
    experienceLabel(),
    "生命 " + state.life + "/" + state.maxLife + " · 魔法 " + state.mag + "/" + state.maxMag,
  ];
  const a = state.attributes;
  for (const [name, low, high] of [["物攻", 2, 3], ["魔攻", 4, 5], ["道术", 6, 7],
                                   ["物防", 8, 9], ["魔防", 10, 11]]) {
    if (a[low] !== undefined && a[high] !== undefined) lines.push(name + " " + a[low] + "–" + a[high]);
    else if (a[low] !== undefined) lines.push(name + "下限 " + a[low]);
    else if (a[high] !== undefined) lines.push(name + "上限 " + a[high]);
  }
  if (a[39] !== undefined) lines.push("倍攻 " + ((10000 + a[39]) / 100) + "%（加成 " + (a[39] / 100) + "%）");
  lines.push("钻石 " + state.eMoney, state.mapName + "（" + state.x + "，" + state.y + "）");
  return lines.filter(Boolean).join("\n");
}

function profile() {
  if (walking || !state) return;
  openPanel(state.name, profileText(), "查看技能", skillPanel);
  byId("panel").classList.add("characterInfo");
}

async function useStone(icon) {
  if (walking || !state || byId("panel").open) return;
  const stone = state.bag.find(item => item.icon === icon && item.usable);
  if (!stone) return;
  walking = true;
  try {
    state = await play("use-item", {item:stone.id, expectedAmount:stone.amount});
    notify("已使用" + stone.name);
  } catch (err) {
    notify(err.message);
    try { state = await play("state"); } catch { return; }
  } finally { walking = false; }
  renderer.show(state);
  drawHud();
}

function regionMap() {
  if (!state || walking) return;
  const map = renderer.map, canvas = byId("regionMap");
  openPanel(state.mapName, "金色为当前位置，蓝色为迎新使者。点击地图选择目的地。");
  byId("panel").classList.add("region");
  canvas.hidden = false;
  const width = 720, height = Math.round(width * map.height / map.width);
  canvas.width = width;
  canvas.height = height;
  // Keep the canvas element and the displayed map at the same aspect ratio for hit testing.
  canvas.style.width = "min(100%, " + (map.width/map.height*56) + "vh)";
  const ctx = canvas.getContext("2d");
  function draw(target) {
    ctx.clearRect(0,0,width,height);
    const image = renderer.image(map.overview);
    if (image) ctx.drawImage(image,0,0,width,height);
    function marker(point,color) {
      ctx.fillStyle = color;
      ctx.beginPath();
      ctx.arc((point.x+0.5)*map.tileWidth*width/map.width,(point.y+0.5)*map.tileHeight*height/map.height,5,0,2*Math.PI);
      ctx.fill(); ctx.strokeStyle = "#18130d"; ctx.stroke();
    }
    marker(state.npc,"#6fcaff");
    marker(state,"#ffe176");
    if (target) marker(target,"#f47860");
  }
  draw();
  const npcSelect = document.createElement("select");
  npcSelect.setAttribute("aria-label","附近人物");
  npcSelect.add(new Option("选择附近人物",""));
  for (const npc of state.npcs) {
    const option = new Option(npc.name + "（" + npc.x + "，" + npc.y + "）" +
      (npc.reachable === false ? " · 无法抵达" : ""),npc.id);
    option.disabled = npc.reachable === false;
    npcSelect.add(option);
  }
  byId("bagItems").append(npcSelect);
  npcSelect.onchange = () => {
    const npc = state.npcs.find(n => n.id === Number(npcSelect.value));
    if (!npc) { draw(); byId("panelAction").hidden = true; return; }
    draw(npc);
    byId("panelText").textContent = npc.name + "（" + npc.x + "，" + npc.y + "）";
    const button = byId("panelAction");
    button.hidden = false;
    button.textContent = "前往对话";
    button.onclick = () => { byId("panel").close(); npc.id === state.npc.id ? talk() : visitNpc(npc.id); };
  };
  canvas.onclick = event => {
    npcSelect.value = "";
    const bounds = canvas.getBoundingClientRect();
    const x = Math.floor((event.clientX-bounds.left)/bounds.width*map.width/map.tileWidth);
    const y = Math.floor((event.clientY-bounds.top)/bounds.height*map.height/map.tileHeight);
    const canWalk = map.walkRows[y]?.[x] === "1";
    draw({x,y});
    byId("panelText").textContent = `（${x}，${y}）` + (canWalk ? "" : " 此处不可通行");
    const button = byId("panelAction");
    button.hidden = !canWalk;
    button.textContent = "前往";
    button.onclick = () => { byId("panel").close(); moveTo(x,y); };
  };
}

function settingsPanel() {
  const enabled = Boolean(state.settings[602]);
  openPanel("设置","点击地面移动 · " + (enabled ? "开启" : "关闭"), enabled ? "关闭点地移动" : "开启点地移动",
    async () => {
      state = await play("settings",{settings:{"602":enabled ? 0 : 1}});
      renderer.show(state);
      settingsPanel();
    });
}

function menu() {
  if (!state || walking) return;
  openPanel("菜单","");
  for (const [name,action] of [["角色",profile],["技能",skillPanel],["背包",() => bag()],
    ["仓库",() => bag(0,false,true)],["地图",regionMap],["设置",settingsPanel],["聊天",chatPanel],
    ["新手礼包",giftPanel]]) {
    if (action === giftPanel && !state.onboarding) continue;
    const entry = document.createElement("button");
    entry.textContent = name;
    entry.onclick = action;
    byId("bagItems").append(entry);
  }
}

function giftPanel() {
  openPanel("新手礼包", "");
  function claimButton(text, claimed, op, body) {
    const button = document.createElement("button");
    button.textContent = text;
    button.disabled = claimed;
    button.onclick = async () => {
      if (walking || claimed) return;
      walking = true;
      byId("panel").inert = true;
      try {
        state = await play(op,body);
        drawHud();
        giftPanel();
      } catch (err) { byId("panelText").textContent = err.message; }
      finally { walking = false; byId("panel").inert = false; }
    };
    byId("bagItems").append(button);
  }
  ["VIP6666","VIP7777","VIP8888"].forEach((code, i) => {
    const gift = i + 1, claimed = state.onboarding.claimed.includes(gift);
    claimButton(code + (claimed ? " · 已领取" : " · 领取"), claimed, "claim-gift", {gift});
  });
  const egg = state.onboarding.firstEgg;
  if (egg) {
    byId("panelText").textContent = "宠物蛋 " + egg.code + " · 孵化槽 " + egg.posId +
      "\n预计完成 " + new Date(egg.readyDt * 1000).toLocaleString();
  } else if (egg === null) claimButton("领取首枚宠物蛋", false, "first-egg", {});
}

function chatPanel() {
  openPanel("聊天","");
  byId("panel").classList.add("chat");
  byId("chatArea").hidden = false;
  const view = chatView, form = byId("chatForm"), input = byId("chatText"), list = byId("chatLog");
  input.value = "";
  list.replaceChildren();
  let reading = false, sending = false, revision = 0;
  async function refresh(body = {}) {
    if (sending || (!body.text && reading)) return;
    const current = ++revision;
    if (body.text) sending = true;
    else reading = true;
    const send = form.querySelector("button");
    if (body.text) send.disabled = true;
    try {
      const {messages} = await play("chat",body);
      if (view !== chatView || current !== revision || !byId("panel").open) return;
      const atEnd = list.scrollTop + list.clientHeight >= list.scrollHeight - 3;
      list.replaceChildren();
      for (const entry of messages) {
        const row = document.createElement("li"), heading = document.createElement("b");
        heading.textContent = (entry.channel === 2 ? "世界" : "附近") + " · " + entry.name + "　";
        row.append(heading,document.createTextNode(entry.text));
        list.append(row);
      }
      if (body.text && input.value.trim() === body.text) input.value = "";
      if (atEnd || body.text) list.scrollTop = list.scrollHeight;
      byId("panelText").textContent = messages.length ? "" : "暂无消息";
    } catch (err) {
      if (view === chatView && current === revision) byId("panelText").textContent = err.message;
    } finally {
      if (body.text) {
        sending = false;
        if (view === chatView) send.disabled = false;
      } else reading = false;
    }
  }
  form.querySelector("button").disabled = false;
  form.onsubmit = event => {
    event.preventDefault();
    const text = input.value.trim();
    if (text) refresh({channel:Number(byId("chatChannel").value),text});
  };
  refresh();
  chatTimer = setInterval(() => refresh(),3000);
}

async function visitNpc(npcId) {
  if (!state || walking) return;
  const npc = state.npcs.find(n => n.id === npcId);
  if (!npc) return;
  if (npc.reachable === false) { notify("无法抵达" + npc.name); return; }
  try {
    if (Math.max(Math.abs(state.x-npc.x),Math.abs(state.y-npc.y)) > 1 && !await moveTo(null,null,npcId)) return;
    function display(info) {
      let message = info.text || (info.name + "（" + info.x + "，" + info.y + "）");
      if (info.destination) message += "\n" + [info.destination.name,info.destination.description,info.destination.condition].filter(Boolean).join("\n");
      if (info.healer) {
        state = {...state,life:info.healer.life,maxLife:info.healer.maxLife,eMoney:info.healer.eMoney};
        const wait = Math.max(0,info.healer.canFreeTime-Math.floor(Date.now()/1000));
        message += "\n生命 " + info.healer.life + "/" + info.healer.maxLife +
          (wait ? " · 免费治疗剩余 " + wait + " 秒" : "") + "\n剩余清除次数 " + info.healer.canClearCdCount;
      }
      openPanel(info.name,message);
      if (info.healer) {
        for (const [title,mode] of [["免费治疗",1],["清除冷却（" + info.healer.clearCost + " 钻石）",2]]) {
          const button = document.createElement("button");
          button.textContent = title;
          button.onclick = async () => {
            byId("bagItems").inert = true;
            try { display(await play("heal",{mode})); } catch (err) { byId("panelText").textContent = err.message; }
            finally { byId("bagItems").inert = false; }
          };
          byId("bagItems").append(button);
        }
      }
    }
    display(await play("visit-npc",{npcId}));
  } catch (err) { notify(err.message); }
}

async function talk() {
  if (!state || walking || byId("panel").open) return;
  try {
    if (Math.max(Math.abs(state.x-state.npc.x), Math.abs(state.y-state.npc.y)) > 1) {
      if (!await moveTo(null, null, state.npc.id)) return;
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
    button.textContent = role.name + " · " + jobs[role.career] + " " + roleProgress(role);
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
  stopProgress();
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
  byId("bag").onclick = () => bag();
  byId("returnStone").onclick = () => useStone("huichengshi");
  byId("randomStone").onclick = () => useStone("suijishi");
  byId("profile").onclick = profile;
  byId("skills").onclick = skillPanel;
  byId("mapButton").onclick = regionMap;
  byId("menu").onclick = menu;
  byId("stopWalk").onclick = () => { if (travel) travel.cancelled = true; };
  byId("mission").onclick = () => state.task.done ? bag() : talk();
  byId("closePanel").onclick = () => byId("panel").close();
  byId("panel").oncancel = event => { if (walking) event.preventDefault(); };
  byId("panel").addEventListener("close",() => {
    if (!byId("panel").open) { clearInterval(chatTimer); chatView++; }
  });
  const joystick = byId("joystick");
  let pointer, direction, stepping = false;
  async function stepJoystick() {
    if (stepping) return;
    stepping = true;
    const clock = {};
    try {
      while (pointer != null && direction && state && !byId("panel").open) {
        if (!await moveTo(state.x + direction[0], state.y + direction[1],null,clock)) break;
      }
    } finally { stepping = false; }
  }
  function steer(event) {
    if (event.pointerId !== pointer) return;
    const box = joystick.getBoundingClientRect();
    const dx = event.clientX - box.left - box.width/2, dy = event.clientY - box.top - box.height/2;
    const distance = Math.hypot(dx,dy), angle = Math.atan2(dy,dx);
    const snap = Math.round(angle/(Math.PI/4)) * Math.PI/4;
    direction = distance > box.width * 0.12 ? [Math.round(Math.cos(snap)), Math.round(Math.sin(snap))] : null;
    const reach = Math.min(distance, box.width*0.3);
    joystick.firstElementChild.style.transform = `translate(${Math.cos(angle)*reach}px,${Math.sin(angle)*reach}px)`;
    if (direction) stepJoystick();
  }
  joystick.onpointerdown = event => {
    if (pointer != null || walking) return;
    pointer = event.pointerId;
    joystick.setPointerCapture(pointer);
    steer(event);
  };
  joystick.onpointermove = steer;
  joystick.onlostpointercapture = () => {
    pointer = direction = null;
    joystick.firstElementChild.style.transform = "";
  };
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
