"use strict";

const assert = require("node:assert/strict");
const {readFileSync} = require("node:fs");
const {join} = require("node:path");
const {test} = require("node:test");
const {createContext,runInContext} = require("node:vm");

test("live state updates preserve movement, reject superseded reads and stop on role changes", async () => {
  const requests = [];
  const initial = {playerId:7, mapId:1, mapName:"比奇省", x:3, y:4, level:1, experienceAwarded:0};
  const context = createContext({
    window:{addEventListener() {}}, document:{getElementById:() => ({})},
    clearInterval() {}, clearTimeout() {}, setInterval(fn) { context.tick = fn; },
    fetch(url) {
      return new Promise(resolve => requests.push({url,reply(value) {
        resolve({ok:true, status:200, json:async () => value});
      }}));
    }
  });
  const run = script => runInContext(script,context);
  run(readFileSync(join(__dirname,"client.js"),"utf8"));
  const entering = run(`
    version = {code_version:"local"}; user = {};
    session = "first";
    rpc = async () => ({loginGameReturn:{pos:{map:1,x:3,y:4},player:{playerId:7}}});
    renderer = {show(){}}; drawHud = notify = () => {};
    enter({playerId:7,sessionKey:{}})
  `);
  await Promise.resolve();
  await new Promise(resolve => setImmediate(resolve));
  requests.shift().reply(initial);
  await entering;
  const first = context.tick();
  run("state.x = 5");
  requests.shift().reply({...initial,x:2,level:7,experience:20000,experienceAwarded:200000});
  await first;
  assert.equal(run("state.x"),5);
  assert.equal(run("state.experienceAwarded"),200000);

  const outstanding = context.tick();
  const use = run('play("use-item",{item:4})');
  await context.tick();
  assert.equal(requests.length,2);
  requests.shift().reply({...initial,level:1,experienceAwarded:0});
  await outstanding;
  assert.equal(run("state.level"),7);
  requests.shift().reply({});
  await use;

  const leaving = context.tick();
  run('session = "second"; state = {playerId:9,level:3}');
  requests.shift().reply({...initial,level:11});
  await leaving;
  assert.equal(run("state.level"),3);
});
