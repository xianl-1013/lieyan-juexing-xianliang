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
    let page, session, status, busy = false;

    function node(parent, name, x, y, w, h) {
        const n = new cc.Node(name);
        n.layer = ui;
        parent.addChild(n);
        n.setPosition(x, y);
        n.addComponent(cc.UITransform).setContentSize(w, h);
        return n;
    }
    function reset() {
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
        l.color = new cc.Color(255, 236, 200, 255);
        l.string = value;
        return l;
    }
    function image(parent, path, x, y, w, h, rect) {
        const n = node(parent, "Picture", x, y, w, h);
        const sprite = n.addComponent(cc.Sprite);
        sprite.sizeMode = cc.Sprite.SizeMode.CUSTOM;
        if (!frames.has(path)) {
            frames.set(path, new Promise((resolve, reject) =>
                cc.assetManager.loadRemote(base + path, (error, asset) => {
                    if (error) return reject(error);
                    const texture = new cc.Texture2D();
                    texture.image = asset;
                    resolve(texture);
                })));
        }
        frames.get(path).then(texture => {
            if (!cc.isValid(n, true)) return;
            const frame = new cc.SpriteFrame();
            frame.texture = texture;
            if (rect) frame.rect = new cc.Rect(rect.x, rect.y, rect.w, rect.h);
            sprite.spriteFrame = frame;
        }).catch(() => { frames.delete(path); console.warn("Local scene image unavailable: " + path); });
        return n;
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
        });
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
        const map = art.map, view = node(page, "Map", 0, 0, 1280, 720);
        const cx = (state.x + 0.5) * map.tileWidth, cy = (state.y + 0.5) * map.tileHeight;
        for (let x = Math.floor((cx-640)/512); x <= Math.floor((cx+640)/512); ++x) {
            for (let y = Math.floor((cy-360)/512); y <= Math.floor((cy+360)/512); ++y) {
                const path = map.chunks[x + "," + y];
                if (path) image(view, path, x*512+256-cx, cy-y*512-256, 512, 512);
            }
        }
        function actor(type, name, x, y) {
            const actor = art.actors[type]["04"], f = actor.frames[0];
            image(view, actor.image, x+(f.dx+f.w/2)*actor.scaleX, y-(f.dy+f.h/2)*actor.scaleY,
                  f.w*actor.scaleX, f.h*actor.scaleY, f);
            label(view, name, x, y-f.dy*actor.scaleY+16, 190, 32, 20);
        }
        actor("guide",state.npc.name,(state.npc.x-state.x)*map.tileWidth,(state.y-state.npc.y)*map.tileHeight);
        actor(state.sex === 2 ? "female" : "male",state.name,0,0);
        view.on(cc.Node.EventType.TOUCH_END, event => run(async () => {
            const tap = event.getLocation();
            const screen = cc.view.getFrameSize();
            const dx = (tap.x / screen.width - 0.5) * 1280;
            const dy = (tap.y / screen.height - 0.5) * 720;
            const next = await request("/native/move", {x:Math.floor((cx+dx)/map.tileWidth),
                y:Math.floor((cy-dy)/map.tileHeight)});
            Object.assign(state,{x:next.x,y:next.y});
            world(state,art);
        }));
        const hud = node(page, "HUD", -418, 310, 405, 60);
        box(hud,dark);
        label(hud,state.mapName+"   ("+state.x+", "+state.y+")",0,0,398,52,28);
        button(page,"退出登录",530,310,170,logout);
        status = label(page,"点击地面移动",0,-325,700,38,21);
        console.info("XL scene ready " + state.mapId + " " + state.x + "," + state.y);
    }
    login();
    console.info("XL login controls ready");
}
