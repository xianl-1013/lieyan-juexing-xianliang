// Runs inside the Cocos engine of the independently signed local client.
function startLocalGame(cc) {
    const base = "http://127.0.0.1:18401";
    const scene = new cc.Scene("LocalGame");
    const canvas = new cc.Node("Canvas");
    canvas.layer = cc.Layers.Enum.UI_2D;
    scene.addChild(canvas);
    const cameraNode = new cc.Node("Camera");
    canvas.addChild(cameraNode);
    cameraNode.setPosition(0, 0, 1000);
    const camera = cameraNode.addComponent(cc.Camera);
    camera.projection = cc.Camera.ProjectionType.ORTHO;
    camera.visibility = cc.Layers.Enum.UI_2D;
    camera.clearFlags = cc.Camera.ClearFlag.ALL;
    camera.far = 2000;
    canvas.addComponent(cc.Canvas).cameraComponent = camera;
    cc.director.runSceneImmediate(scene);
    console.info("XL local canvas ready");
    const ui = cc.Layers.Enum.UI_2D;
    const frames = new Map();
    let page, session, status, stopWorld, busy = false;
    let writingState = 0, stateRevision = 0;
    const stateWrites = new Set(["talk","claim","claim-gift","first-egg","heal","visit-npc","use-item","transfer","settings","skill-slots"]);

    function node(parent, name, x, y, w, h) {
        const n = new cc.Node(name);
        n.layer = ui;
        parent.addChild(n);
        n.setPosition(x, y);
        n.addComponent(cc.UITransform).setContentSize(w, h);
        return n;
    }
    function reset() {
        if (stopWorld) { stopWorld(); stopWorld = null; }
        if (page) { page.removeFromParent(); page.destroy(); }
        page = node(canvas, "Page", 0, 0, 1280, 720);
        const size = cc.view.getVisibleSize();
        page.setScale(size.width/1280, size.height/720, 1);
        status = null;
    }
    function box(n, color) {
        const size = n.getComponent(cc.UITransform).contentSize;
        const file = color === gold ? "btn_primary_blank_normal.png" :
            color === dark ? "panel_frame.png" : "input_box.png";
        image(n, "/art/ui/" + file, 0, 0, size.width, size.height);
    }
    const dark = new cc.Color(31, 22, 18, 236);
    const gold = new cc.Color(149, 78, 28, 255);
    function label(parent, value, x, y, w, h, size) {
        const n = node(parent, "Text", x, y, w, h);
        const l = n.addComponent(cc.Label);
        l.fontSize = size; l.lineHeight = size + 6;
        l.overflow = cc.Label.Overflow.SHRINK;
        l.enableWrapText = true;
        l.color = new cc.Color(255, 236, 200, 255);
        l.string = value;
        return l;
    }
    const spriteFrames = new Map();
    function spriteFrame(path, rect) {
        const key = path + (rect ? ":" + rect.x + "," + rect.y : "");
        if (!spriteFrames.has(key)) {
            if (!frames.has(path)) {
                frames.set(path, new Promise((resolve, reject) => {
                    const local = "local-icons/" + path.slice("/art/ui/".length);
                    const packaged = path.startsWith("/art/ui/") && globalThis.jsb?.fileUtils?.isFileExist(local);
                    function loaded(error, asset) {
                        if (error) return reject(error);
                        const texture = new cc.Texture2D();
                        texture.image = asset;
                        resolve(texture);
                    }
                    if (packaged) {
                        cc.assetManager.loadRemote(local, (error, asset) => {
                            if (error) cc.assetManager.loadRemote(base + path, loaded);
                            else loaded(null, asset);
                        });
                    } else cc.assetManager.loadRemote(base + path, loaded);
                }).catch(error => { frames.delete(path); throw error; }));
            }
            spriteFrames.set(key, frames.get(path).then(texture => {
                const frame = new cc.SpriteFrame();
                frame.texture = texture;
                if (rect) frame.rect = new cc.Rect(rect.x, rect.y, rect.w, rect.h);
                return frame;
            }).catch(error => { spriteFrames.delete(key); throw error; }));
        }
        return spriteFrames.get(key);
    }
    function image(parent, path, x, y, w, h, rect, onMissing) {
        const n = node(parent, "Picture", x, y, w, h);
        const sprite = n.addComponent(cc.Sprite);
        sprite.sizeMode = cc.Sprite.SizeMode.CUSTOM;
        spriteFrame(path, rect).then(frame => {
            if (cc.isValid(n, true)) sprite.spriteFrame = frame;
        }).catch(() => {
            if (onMissing && cc.isValid(n, true)) onMissing();
            else if (!onMissing) console.warn("Local scene image unavailable: " + path);
        });
        return n;
    }
    function releaseMapImages(visible, keepCached) {
        const paths = [...frames.keys()].filter(path => path.startsWith("/art/map/") && !visible.has(path));
        for (const path of paths.slice(0, Math.max(0, paths.length-keepCached))) {
            const texture = frames.get(path), frame = spriteFrames.get(path);
            frames.delete(path);
            spriteFrames.delete(path);
            Promise.all([frame,texture]).then(([spriteFrame,tex]) => {
                spriteFrame.destroy();
                const asset = tex.image;
                tex.destroy();
                // A later request can reuse the same remote ImageAsset while its texture is distinct.
                if (!frames.has(path) && asset) cc.assetManager.releaseAsset(asset);
            }).catch(() => {});
        }
    }
    function button(parent, title, x, y, w, action) {
        const n = node(parent, title, x, y, w, 54);
        box(n, gold);
        label(n, title, 0, 0, w, 50, 24);
        n.on(cc.Node.EventType.TOUCH_END, () => run(action));
    }
    async function run(action) {
        if (busy) return;
        busy = true;
        try { await action(); }
        catch (e) { if (status) status.string = e.message || String(e); }
        finally { busy = false; }
    }
    function request(path, body) {
        const writes = stateWrites.has(path.slice("/native/".length));
        if (writes) { writingState++; stateRevision++; }
        return new Promise((resolve, reject) => {
            const xhr = new XMLHttpRequest();
            xhr.open(body ? "POST" : "GET", base + path, true);
            xhr.timeout = 10000;
            if (body) xhr.setRequestHeader("Content-Type", "application/json");
            if (session) xhr.setRequestHeader("Authorization", "Bearer " + session);
            xhr.onload = () => {
                try {
                    const data = JSON.parse(xhr.responseText);
                    if (xhr.status !== 200) throw new Error(data.error || "请求失败");
                    resolve(data);
                } catch (e) { reject(e); }
            };
            xhr.onerror = xhr.ontimeout = () => reject(new Error("连接本地服务失败，请重试"));
            xhr.send(body ? JSON.stringify(body) : null);
        }).finally(() => { if (writes) writingState--; });
    }
    function field(parent, y, hint, password) {
        const n = node(parent, hint, 0, y, 326, 50);
        box(n, new cc.Color(68, 51, 40, 255));
        const e = n.addComponent(cc.EditBox);
        e.inputMode = cc.EditBox.InputMode.SINGLE_LINE;
        if (password) e.inputFlag = cc.EditBox.InputFlag.PASSWORD;
        if (e.textLabel) e.textLabel.node.active = false;
        if (e.placeholderLabel) e.placeholderLabel.node.active = false;
        e.textLabel = label(n, "", 0, 0, 306, 42, 23);
        e.placeholderLabel = label(n, hint, 0, 0, 306, 42, 23);
        e.placeholder = hint;
        return e;
    }
    function backdrop() {
        image(page, "/remote/login/native/54/54062c2f-296b-4266-bd71-c35076e2aed4.f7822.jpg",
              0, 0, 1280, 720);
    }
    function login() {
        reset(); backdrop();
        const panel = node(page, "Login", 0, -45, 432, 312);
        box(panel, dark);
        label(panel, "贤良版 · 本地测试服", 0, 113, 400, 42, 30);
        const account = field(panel, 49, "账号", false);
        account.string = cc.sys.localStorage.getItem("xl.account") || "";
        const password = field(panel, -12, "密码", true);
        status = label(panel, "", 0, -122, 425, 32, 18);
        button(panel, "登  录", 0, -78, 222, async () => {
            const result = await request("/native/login", {name: account.string, password: password.string});
            session = result.session;
            cc.sys.localStorage.setItem("xl.account", account.string);
            roles(result.roles);
        });
    }
    function roles(list) {
        reset(); backdrop();
        const panel = node(page, "Roles", 0, 0, 500, 340);
        box(panel, dark);
        label(panel, "本地测试服 · 选择角色", 0, 128, 460, 50, 29);
        let index = 0;
        const name = label(panel, list.length ? list[0].name : "当前账号还没有角色", 0, 47, 450, 60, 35);
        if (list.length > 1) button(panel, "下一位", 165, 45, 112, () => {
            index = (index + 1) % list.length; name.string = list[index].name;
        });
        status = label(panel, "", 0, -134, 470, 32, 18);
        if (list.length) button(panel, "进入比奇省", 0, -28, 268, async () => {
            const state = await request("/native/enter", {playerId:list[index].playerId});
            const art = await request("/art/scene.json");
            world(state, art);
        });
        button(panel, "返回登录", 0, -94, 180, logout);
    }
    async function logout() {
        try { await request("/native/logout", {}); }
        finally { session = null; login(); }
    }
    function world(state, art) {
        reset();
        const map = art.map, size = map.chunkSize;
        const view = node(page, "Map", 0, 0, 1280, 720);
        const ground = node(view, "Terrain", 0, 0, 0, 0);
        const chunks = new Map();
        let x = state.x, y = state.y, facing = 4, motion, travel, dialog, chatTimer, lastChunkBounds;
        function remove(n) { n.removeFromParent(); n.destroy(); }
        function actor(type, name) {
            const root = node(view, name, 0, 0, 140, 180);
            const body = node(root, "Actor", 0, 0, 1, 1);
            const sprite = body.addComponent(cc.Sprite);
            sprite.sizeMode = cc.Sprite.SizeMode.CUSTOM;
            const caption = label(root, name, 0, 95, 200, 32, 20);
            let current;
            return {root, draw(direction, walking, time) {
                const key = (walking ? "2" : "0") + Math.min(direction, 8 - direction);
                const anim = art.actors[type][key];
                const f = anim.frames[Math.floor(time / anim.interval) % anim.frames.length];
                const mirror = direction > 4 ? -1 : 1;
                body.setScale(mirror, 1, 1);
                body.setPosition(mirror * (f.dx + f.w / 2) * anim.scaleX, -(f.dy + f.h / 2) * anim.scaleY);
                caption.node.setPosition(0, -f.dy * anim.scaleY + 16);
                if (f === current) return;
                current = f;
                body.getComponent(cc.UITransform).setContentSize(f.w * anim.scaleX, f.h * anim.scaleY);
                spriteFrame(anim.image, f).then(frame => {
                    if (current === f && cc.isValid(body, true)) sprite.spriteFrame = frame;
                }).catch(() => { if (current === f) current = null; });
            }};
        }
        const guide = actor("guide", state.npc.name);
        const townspeople = state.npcs.filter(n => n.id !== state.npc.id).map(npc => {
            const title = label(ground,npc.name,(npc.x+0.5)*map.tileWidth,
                -(npc.y+0.5)*map.tileHeight+16,150,32,18).node;
            title.on(cc.Node.EventType.TOUCH_END,event => {
                event.propagationStopped = true;
                if (!dialog) run(() => visit(npc));
            });
            return title;
        });
        const player = actor(state.sex === 2 ? "female" : "male", state.name);
        const location = label(page, "", -425, 320, 400, 44, 23);
        const progress = label(page, "", -195, -250, 410, 46, 21);
        const gain = label(page, "", -195, -210, 410, 40, 20);
        let profileLabels, gainUntil = 0, lastAwarded = state.experienceAwarded;
        let active = true, loadingProgress = false;
        const stones = ["huichengshi","suijishi"].map((icon, i) => {
            const key = image(page, "/art/ui/" + icon + ".png", 498 + 70*i, 240, 56, 56);
            const count = label(key, "", 14, -18, 42, 22, 16);
            key.on(cc.Node.EventType.TOUCH_END, event => {
                event.propagationStopped = true;
                if (dialog) return;
                run(async () => {
                    const item = state.bag.find(it => it.icon === icon && it.usable);
                    if (!item) return;
                    try {
                        update(await request("/native/use-item", {item:item.id, expectedAmount:item.amount}));
                        status.string = "已使用" + item.name;
                    } catch (err) {
                        update(await request("/native/state", {}));
                        throw err;
                    }
                });
            });
            return {icon,key,count};
        });
        function experienceLabel() {
            if (state.experience == null) return "";
            return "经验 " + state.experience + (state.nextLevelExperience > 0 ? "/" + state.nextLevelExperience : "") +
                (state.level === state.maxLevel ? " · 满级" : "");
        }
        function drawProgress() {
            progress.string = state.level + "级　" + experienceLabel();
            if (lastAwarded != null && state.experienceAwarded > lastAwarded) {
                gain.string = "经验 +" + (state.experienceAwarded - lastAwarded);
                gainUntil = performance.now() + 2800;
            }
            lastAwarded = state.experienceAwarded;
            if (profileLabels) drawProfile();
            for (const {icon,key,count} of stones) {
                const item = state.bag.find(it => it.icon === icon && it.usable);
                key.active = Boolean(item);
                if (item) count.string = String(item.amount);
            }
        }
        const progressTimer = setInterval(async () => {
            if (loadingProgress || writingState || !active) return;
            const before = state, revision = stateRevision;
            loadingProgress = true;
            try {
                const fresh = await request("/native/state", {});
                if (!active || state !== before || revision !== stateRevision || fresh.playerId !== state.playerId) return;
                for (const key of ["level","careerLevel","experience","nextLevelExperience","experienceAwarded",
                                   "maxLevel","attributes","life","maxLife","mag","maxMag","eMoney"]) {
                    if (key in fresh) state[key] = fresh[key];
                }
                drawProgress();
            } catch { /* Retry on the next tick while this role is active. */ }
            finally { loadingProgress = false; }
        }, 1000);
        drawProgress();
        function draw(time) {
            if (gain.string && time >= gainUntil) gain.string = "";
            if (motion) {
                const progress = Math.max(0, time - motion.start) / (233000 / state.speed);
                const step = Math.min(Math.floor(progress), motion.points.length - 2);
                const [fromX, fromY] = motion.points[step], [toX, toY] = motion.points[step + 1];
                const amount = Math.min(1, progress - step);
                x = fromX + (toX - fromX) * amount;
                y = fromY + (toY - fromY) * amount;
                facing = (Math.round(Math.atan2(toX - fromX, fromY - toY) / (Math.PI / 4)) + 8) % 8;
                if (progress >= motion.points.length - 1) { motion.resolve(); motion = null; }
            }
            const cx = (x + 0.5) * map.tileWidth, cy = (y + 0.5) * map.tileHeight;
            ground.setPosition(-cx, cy);
            const left = Math.floor((cx-640)/size), right = Math.floor((cx+640)/size);
            const top = Math.floor((cy-360)/size), bottom = Math.floor((cy+360)/size);
            const bounds = [left,right,top,bottom].join(",");
            if (lastChunkBounds !== bounds) {
                const visible = new Set();
                for (let i = left; i <= right; i++) for (let j = top; j <= bottom; j++) {
                    const key = i + "," + j, path = map.chunks[key];
                    if (!path) continue;
                    visible.add(key);
                    if (!chunks.has(key)) chunks.set(key, image(ground, path,
                        (i+0.5)*size, -(j+0.5)*size, size, size));
                }
                for (const [key,n] of chunks) if (!visible.has(key)) { remove(n); chunks.delete(key); }
                townspeople.forEach(n => n.setSiblingIndex(ground.children.length-1));
                releaseMapImages(new Set([...visible].map(key => map.chunks[key])),12);
                lastChunkBounds = bounds;
            }
            guide.root.setPosition((state.npc.x-x)*map.tileWidth, (y-state.npc.y)*map.tileHeight);
            guide.draw(4, false, time);
            player.draw(facing, Boolean(motion), time);
            location.string = state.mapName + " （" + Math.round(x) + "，" + Math.round(y) + "）";
        }
        const tick = () => draw(performance.now());
        cc.director.on(cc.Director.EVENT_AFTER_UPDATE, tick);
        stopWorld = () => {
            active = false;
            clearInterval(progressTimer);
            close();
            cc.director.off(cc.Director.EVENT_AFTER_UPDATE, tick);
            releaseMapImages(new Set(),0);
        };
        tick();
        const stop = node(page,"停下",20,-235,124,54);
        box(stop,gold);
        label(stop,"停下",0,0,120,48,23);
        stop.active = false;
        stop.on(cc.Node.EventType.TOUCH_END,() => { if (travel) travel.cancelled = true; });
        async function move(toX, toY, npcId, clock = {}) {
            const route = npcId == null ? await request("/native/move", {x:toX,y:toY,preview:true})
                : await request("/native/approach-npc",{npcId,preview:true});
            travel = {cancelled:false};
            stop.active = route.path.length > 1;
            try {
                for (const [tx,ty] of route.path) {
                    if (travel.cancelled) return false;
                    const next = await request("/native/move",{x:tx,y:ty});
                    const now = performance.now(), stepMs = 233000 / state.speed;
                    const start = Math.max(clock.next ?? now, now - Math.min(60,stepMs/3));
                    if (next.path.length) await new Promise(resolve => {
                        motion = {points:[[x,y], ...next.path], start, resolve};
                    });
                    clock.next = start + next.path.length * stepMs;
                    x = state.x = next.x;
                    y = state.y = next.y;
                }
                return !travel.cancelled;
            } finally {
                stop.active = false;
                travel = null;
            }
        }
        function close() {
            clearInterval(chatTimer);
            profileLabels = null;
            if (dialog) { remove(dialog); dialog = null; }
        }
        function panel(title) {
            close();
            dialog = node(page, "Modal", 0, 0, 1280, 720);
            dialog.on(cc.Node.EventType.TOUCH_END, event => { event.propagationStopped = true; });
            const card = node(dialog, "Panel", 0, 0, 1000, 590);
            box(card, dark);
            label(card, title, 0, 216, 690, 46, 28);
            button(card, "关闭", 379, 215, 100, close);
            return card;
        }
        const update = next => { state = next; x = state.x; y = state.y; drawProgress(); };
        async function talk() {
            if (Math.max(Math.abs(x-state.npc.x),Math.abs(y-state.npc.y)) > 1) {
                if (!await move(null,null,state.npc.id)) return;
            }
            update(await request("/native/talk", {}));
            const card = panel(state.npc.name), task = state.task;
            label(card, task.done ? "职业技能书已发放。" : task.dialog, 0, 55, 770, 120, 24);
            if (task.done) button(card, "打开背包", 0, -95, 228, () => bag());
            else button(card, task.id === 1000 ? "领取见面礼" : "领取职业技能书", 0, -95, 228, async () => {
                update(await request("/native/claim", {taskId:task.id}));
                bag();
            });
        }
        function showSkills() {
            const card = panel("技能");
            const learned = state.skills;
            label(card, learned.length ? learned.map(s => s.name + " " + s.level + "级").join("　")
                : "尚未学习技能，可在背包中使用本职业技能书。",0,130,800,65,23);
            if (!learned.length) return;
            for (let slot = 1; slot <= 7; slot++) {
                const equipped = learned.find(s => s.id === state.skillSlots[slot]);
                button(card,slot + " · " + (equipped?.name || "空"),-315+(slot-1)%4*210,
                    45-Math.floor((slot-1)/4)*85,190,() => chooseSlot(slot));
            }
        }
        function chooseSlot(slot) {
            const card = panel("快捷栏 " + slot);
            const picks = [{id:0,name:"清空"},...state.skills];
            picks.forEach((skill,i) => button(card,skill.name,-290+i%3*290,90-Math.floor(i/3)*85,210,async () => {
                const next = {...state.skillSlots,[slot]:skill.id};
                for (const key of Object.keys(next)) {
                    if (Number(key) !== slot && next[key] === skill.id) next[key] = 0;
                }
                update(await request("/native/skill-slots",{slots:next}));
                showSkills();
            }));
        }
        function showProfile() {
            const card = panel("角色");
            profileLabels = {title:label(card,"",0,146,760,58,30), details:label(card,"",0,0,850,256,22)};
            drawProfile();
            button(card, "技能", 0,-186,190,showSkills);
        }
        function drawProfile() {
            profileLabels.title.string = state.name + " · " + ["","战士","法师","道士"][state.career] + " " +
                state.careerLevel + "转 " + state.level + "级";
            const lines = [experienceLabel(), "生命 " + state.life + "/" + state.maxLife + " · 魔法 " + state.mag + "/" + state.maxMag];
            const a = state.attributes;
            for (const [name, low, high] of [["物攻",2,3],["魔攻",4,5],["道术",6,7],["物防",8,9],["魔防",10,11]]) {
                if (a[low] !== undefined && a[high] !== undefined) lines.push(name + " " + a[low] + "–" + a[high]);
                else if (a[low] !== undefined) lines.push(name + "下限 " + a[low]);
                else if (a[high] !== undefined) lines.push(name + "上限 " + a[high]);
            }
            if (a[39] !== undefined) lines.push("倍攻 " + ((10000 + a[39]) / 100) + "%（加成 " + (a[39] / 100) + "%）");
            lines.push("钻石 " + state.eMoney);
            profileLabels.details.string = lines.filter(Boolean).join("\n");
        }
        function settings() {
            const card = panel("设置"), enabled = Boolean(state.settings[602]);
            label(card, "点击地面移动 · " + (enabled ? "开启" : "关闭"),0,65,550,64,26);
            button(card, enabled ? "关闭点地移动" : "开启点地移动",0,-50,260,async () => {
                update(await request("/native/settings",{settings:{"602":enabled ? 0 : 1}}));
                settings();
            });
        }
        function mapPanel() {
            const card = panel(state.mapName), h = 310, w = Math.min(740,h*map.width/map.height);
            const overview = image(card,map.overview,0,22,w,h);
            function marker(point, symbol) {
                label(overview,symbol,((point.x+0.5)*map.tileWidth/map.width-0.5)*w,
                    (0.5-(point.y+0.5)*map.tileHeight/map.height)*h,28,28,22);
            }
            marker(state.npc,"◇");
            marker(state,"●");
            const info = label(card,"● 当前位置　◇ 迎新使者",0,-155,610,42,20);
            let destination;
            overview.on(cc.Node.EventType.TOUCH_END,event => {
                event.propagationStopped = true;
                const p = event.getUILocation();
                const local = overview.getComponent(cc.UITransform).convertToNodeSpaceAR(new cc.Vec3(p.x,p.y,0));
                const tx = Math.floor((local.x/w+0.5)*map.width/map.tileWidth);
                const ty = Math.floor((0.5-local.y/h)*map.height/map.tileHeight);
                destination = map.walkRows[ty]?.[tx] === "1" ? [tx,ty] : null;
                info.string = "（" + tx + "，" + ty + "）" + (destination ? "" : " 此处不可通行");
            });
            button(card,"前往",185,-212,180,async () => {
                if (!destination) { info.string = "请选择可通行的格子"; return; }
                close();
                await move(...destination);
            });
            button(card,"附近人物",-100,-212,180,() => npcList());
        }
        function npcList(pageIndex = 0) {
            const card = panel("附近人物"), start = pageIndex*12;
            state.npcs.slice(start,start+12).forEach((npc,i) => button(card,npc.name + (npc.reachable === false ? " · 无法抵达" : ""),
                -310+(i%4)*209,116-Math.floor(i/4)*90,195,() => visit(npc)));
            if (pageIndex > 0) button(card,"上页",-120,-202,130,() => npcList(pageIndex-1));
            if (start+12 < state.npcs.length) button(card,"下页",120,-202,130,() => npcList(pageIndex+1));
        }
        async function visit(npc) {
            if (npc.reachable === false) {
                const card = panel(npc.name);
                label(card,"无法抵达",0,0,520,60,24);
                return;
            }
            close();
            if (npc.id === state.npc.id) { await talk(); return; }
            if (Math.max(Math.abs(x-npc.x),Math.abs(y-npc.y)) > 1 && !await move(null,null,npc.id)) return;
            function display(info) {
                const card = panel(info.name);
                const lines = [info.text || info.name];
                if (info.destination) lines.push(info.destination.name,info.destination.description,info.destination.condition);
                if (info.healer) {
                    state = {...state,life:info.healer.life,maxLife:info.healer.maxLife,eMoney:info.healer.eMoney};
                    const wait = Math.max(0,info.healer.canFreeTime-Math.floor(Date.now()/1000));
                    lines.push("生命 " + info.healer.life + "/" + info.healer.maxLife +
                        (wait ? " · 免费治疗剩余 " + wait + " 秒" : "") + " · 剩余清除次数 " + info.healer.canClearCdCount);
                }
                const message = label(card,lines.filter(Boolean).join("\n"),0,35,780,180,23);
                if (info.healer) [["免费治疗",1],["清除冷却（" + info.healer.clearCost + " 钻石）",2]].forEach(([name,mode],i) =>
                    button(card,name,-145+i*290,-113,230,async () => {
                        try { display(await request("/native/heal",{mode})); }
                        catch (error) { message.string = error.message; }
                    }));
            }
            display(await request("/native/visit-npc",{npcId:npc.id}));
        }
        function menu() {
            const card = panel("菜单");
            const entries = [["角色",showProfile],["技能",showSkills],["背包",() => bag()],
                ["仓库",() => bag(true)],["地图",mapPanel],["设置",settings],["聊天",chat]];
            if (state.onboarding) entries.push(["新手礼包",gifts]);
            entries.forEach(([name,action], i) => button(card,name,-230+i%3*230,
                57-Math.floor(i/3)*100,195,action));
        }
        function gifts() {
            const card = panel("新手礼包");
            const message = label(card,"",0,-184,770,50,22);
            async function claim(op, body) {
                try { update(await request("/native/" + op,body)); gifts(); }
                catch (err) { message.string = err.message; }
            }
            ["VIP6666","VIP7777","VIP8888"].forEach((code,i) => {
                const gift = i + 1, left = (i-1)*268;
                if (state.onboarding.claimed.includes(gift)) {
                    label(card,code + " · 已领取",left,30,256,58,24);
                    return;
                }
                button(card,code + " · 领取",left,30,256,() => claim("claim-gift",{gift}));
            });
            const egg = state.onboarding.firstEgg;
            if (egg) {
                label(card,"宠物蛋 " + egg.code + " · 孵化槽 " + egg.posId + "\n预计完成 " +
                    new Date(egg.readyDt * 1000).toLocaleString(),0,-70,770,92,22);
            } else if (egg === null) {
                button(card,"领取首枚宠物蛋",0,-70,280,() => claim("first-egg",{}));
            }
        }
        function chat() {
            const card = panel("聊天"), owner = dialog;
            let channel = 2, messages = [], history = 0, reading = false, sending = false, revision = 0;
            const log = label(card,"",0,50,790,230,22);
            const channelName = label(card,"世界",-346,-102,140,40,20);
            const input = field(card,-100,"输入消息",false);
            input.maxLength = 256;
            const message = label(card,"",0,-158,660,40,19);
            function drawLog() {
                const end = Math.max(0,messages.length-history*5);
                log.string = messages.slice(Math.max(0,end-5),end).map(entry =>
                    (entry.channel === 2 ? "世界" : "附近") + " · " + entry.name + "　" + entry.text).join("\n") || "暂无消息";
            }
            async function load(body = {}) {
                if (sending || (!body.text && reading)) return;
                if (body.text) sending = true;
                else reading = true;
                const current = ++revision;
                try {
                    const data = await request("/native/chat",body);
                    if (dialog !== owner || current !== revision) return;
                    if (body.text) {
                        history = 0;
                        if (input.string.trim() === body.text) input.string = "";
                    }
                    message.string = "";
                    messages = data.messages;
                    drawLog();
                } catch (error) {
                    if (dialog === owner && current === revision) message.string = error.message;
                } finally {
                    if (body.text) sending = false;
                    else reading = false;
                }
            }
            button(card,"换频道",-244,-100,130,() => {
                channel = channel === 2 ? 13 : 2;
                channelName.string = channel === 2 ? "世界" : "附近";
            });
            button(card,"发送",269,-100,140,() => {
                const text = input.string.trim();
                if (text) return load({channel,text});
            });
            button(card,"较早",-96,-210,136,() => { if (messages.length > (history+1)*5) history++; drawLog(); });
            button(card,"较新",96,-210,136,() => { history = Math.max(0,history-1); drawLog(); });
            load();
            chatTimer = setInterval(() => load(),3000);
        }
        const categories = [["全部",0],["特殊装备",2],["外形碎片",5],["战装戒指",1],["巅峰装备",4]];
        function bag(stored = false, type = 0, pageIndex = 0, sorted = false, message = "") {
            const items = (stored ? state.warehouse : state.bag).filter(item => !type || item.bagType === type);
            if (sorted) items.sort((a,b) => a.bagType - b.bagType || a.id - b.id);
            const card = panel(stored ? "仓库" : "背包");
            if (!stored) categories.forEach(([name,key], i) => {
                button(card, (key === type ? "· " : "") + name, -362 + i*145, 147, 140, () => bag(false,key));
            });
            button(card, stored ? "背包" : "仓库", 365,147,122, () => bag(!stored));
            const capacity = stored ? state.warehouseCapacity : state.bagCapacity;
            const perPage = 33, pages = Math.max(1, Math.ceil(capacity/perPage));
            const details = label(card, message, 0,-106,840,76,18);
            const list = items.slice(pageIndex*perPage,(pageIndex+1)*perPage);
            let lastItem, lastTap = 0;
            async function change(item, transfer) {
                try {
                    const next = transfer ? await request("/native/transfer", {from:stored ? 2 : 0,to:stored ? 0 : 2,
                        item:item.id,amount:item.amount,expectedAmount:item.amount})
                        : await request("/native/use-item", {item:item.id,expectedAmount:item.amount});
                    update(next);
                    bag(stored,type,pageIndex,sorted,(transfer ? (stored ? "已取出" : "已存入") : "已使用") + item.name);
                } catch (error) {
                    update(await request("/native/state", {}));
                    bag(stored,type,pageIndex,sorted,error.message);
                }
            }
            let actions;
            for (let i = 0; i < Math.min(perPage, capacity - pageIndex*perPage); i++) {
                const slot = node(card, "Slot", -385+(i%11)*77, 80-Math.floor(i/11)*60, 73,56);
                box(slot, new cc.Color(68,51,40,255));
                const item = list[i];
                if (!item) continue;
                const showName = () => label(slot,item.name,0,4,70,35,13);
                if (typeof item.icon === "string" && /^[A-Za-z0-9_-]+$/.test(item.icon)) {
                    image(slot,"/art/ui/"+item.icon+".png",0,2,42,42,undefined,showName);
                } else showName();
                label(slot,String(item.amount),20,-15,30,20,14);
                slot.on(cc.Node.EventType.TOUCH_END, event => {
                    event.propagationStopped = true;
                    run(async () => {
                        const now = Date.now();
                        if (lastItem === item && now-lastTap < 400 && (stored || item.usable)) {
                            await change(item, stored);
                            return;
                        }
                        lastItem = item; lastTap = now;
                        details.string = item.name + " × " + item.amount + "  " + item.description;
                        if (actions) remove(actions);
                        actions = node(card,"物品操作",0,0,0,0);
                        button(actions,stored ? "取出" : "存入仓库",-80,-160,160,() => change(item,true));
                        if (!stored && item.usable) button(actions,"使用一个",100,-160,160,() => change(item,false));
                    });
                });
            }
            const occupied = (stored ? state.warehouse : state.bag).length;
            label(card, occupied + "/" + capacity + " 格   " + (pageIndex+1) + "/" + pages + " 页",
                -270,-201,330,34,19);
            if (pageIndex > 0) button(card,"上页",10,-210,90,() => bag(stored,type,pageIndex-1,sorted));
            if (pageIndex+1 < pages) button(card,"下页",120,-210,90,() => bag(stored,type,pageIndex+1,sorted));
            button(card,"整理",290,-210,130,() => bag(stored,type,0,true,"已整理"));
        }
        guide.root.on(cc.Node.EventType.TOUCH_END, event => {
            event.propagationStopped = true;
            if (!dialog) run(talk);
        });
        view.on(cc.Node.EventType.TOUCH_END, event => {
            if (dialog || !state.settings[602]) return;
            const p = event.getUILocation();
            const local = view.getComponent(cc.UITransform).convertToNodeSpaceAR(new cc.Vec3(p.x,p.y,0));
            run(() => move(Math.floor(x+0.5+local.x/map.tileWidth),Math.floor(y+0.5-local.y/map.tileHeight)));
        });
        button(page,"任务", -526,241,144,talk);
        const stick = node(page,"摇杆",-520,-230,164,164);
        box(stick,dark);
        const knob = node(stick,"方向",0,0,62,62);
        box(knob,gold);
        let touchId = null, steerDir;
        function steer(event) {
            if (event.getID() !== touchId) return;
            const p = event.getUILocation();
            const point = stick.getComponent(cc.UITransform).convertToNodeSpaceAR(new cc.Vec3(p.x,p.y,0));
            const distance = Math.hypot(point.x,point.y), angle = Math.atan2(point.y,point.x);
            const snap = Math.round(angle/(Math.PI/4)) * Math.PI/4;
            const reach = Math.min(48,distance);
            knob.setPosition(Math.cos(angle)*reach,Math.sin(angle)*reach);
            steerDir = distance > 16 ? [Math.round(Math.cos(snap)),-Math.round(Math.sin(snap))] : null;
            if (steerDir) run(async () => {
                const clock = {};
                while (touchId != null && steerDir && !dialog) await move(x+steerDir[0],y+steerDir[1],null,clock);
            });
        }
        function release(event) {
            if (event.getID() !== touchId) return;
            touchId = steerDir = null;
            knob.setPosition(0,0);
        }
        stick.on(cc.Node.EventType.TOUCH_START,event => {
            if (touchId != null || busy || dialog) return;
            touchId = event.getID();
            steer(event);
        });
        stick.on(cc.Node.EventType.TOUCH_MOVE,steer);
        stick.on(cc.Node.EventType.TOUCH_END,release);
        stick.on(cc.Node.EventType.TOUCH_CANCEL,release);
        button(page,"角色", 130,-305,120,showProfile);
        button(page,"背包", 267,-305,120,() => bag());
        button(page,"菜单", 402,-305,120,menu);
        button(page,"退出", 536,-305,120,logout);
        status = label(page,"",-285,-305,590,52,19);
    }
    login();
    console.info("XL login controls ready");
}
