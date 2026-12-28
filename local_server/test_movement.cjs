"use strict";

const assert = require("node:assert/strict");
const {readFileSync} = require("node:fs");
const {join} = require("node:path");
const {test} = require("node:test");
const {createContext,runInContext,runInNewContext} = require("node:vm");

const sandbox = {window:{}};
runInNewContext(readFileSync(join(__dirname,"scene.js"),"utf8"),sandbox);

test("movement uses the character's speed for cardinal and diagonal grid steps", () => {
  for (const speed of [350,700,1200]) {
    let complete = false;
    const scene = Object.create(sandbox.window.GameScene.prototype);
    scene.state = {speed};
    scene.motion = {start:100,points:[[0,0],[1,0],[2,1]],resolve() { complete = true; }};
    const stepMs = 233000/speed;
    scene.advance(100 + stepMs/2);
    assert.ok(Math.abs(scene.x - 0.5) < 1e-8);
    assert.equal(scene.y,0);
    assert.equal(scene.direction,2);
    scene.advance(100 + 1.5*stepMs);
    assert.ok(Math.abs(scene.x - 1.5) < 1e-8);
    assert.ok(Math.abs(scene.y - 0.5) < 1e-8);
    assert.equal(scene.direction,3);
    assert.equal(complete,false);
    scene.advance(101 + 2*stepMs);
    assert.equal(scene.x,2);
    assert.equal(scene.y,1);
    assert.equal(scene.motion,null);
    assert.equal(complete,true);
  }
});

test("a long route keeps its pace across acknowledgements and commits each tile", async () => {
  const elements = new Map();
  const context = createContext({
    window:{addEventListener() {}},
    document:{getElementById(id) {
      if (!elements.has(id)) elements.set(id,{});
      return elements.get(id);
    }},
    time:0, persisted:[], starts:[]
  });
  runInContext(readFileSync(join(__dirname,"client.js"),"utf8"),context);
  const done = await runInContext(`
    const performance = {now:() => time};
    state = {x:0,y:0,speed:1200};
    drawHud = () => {};
    play = async (op, body) => {
      time += 6;
      if (body.preview) return {path:Array.from({length:10},(_,i) => [i+1,0])};
      persisted.push(body.x);
      return {x:body.x,y:0,path:[[body.x,0]]};
    };
    renderer = {show() {}, async walk(path, start) {
      starts.push(start);
      const lastFrame = (start + 233000/state.speed)/(1000/60);
      time = Math.ceil(lastFrame)*1000/60;
    }};
    moveTo(10,0)
  `,context);
  assert.equal(done,true);
  assert.deepEqual(context.persisted,[1,2,3,4,5,6,7,8,9,10]);
  assert.ok(context.time >= 10*233000/1200 && context.time < 1980);
  assert.ok(Math.abs(context.starts[9]-context.starts[0]-9*233000/1200) < 1e-8);
});
