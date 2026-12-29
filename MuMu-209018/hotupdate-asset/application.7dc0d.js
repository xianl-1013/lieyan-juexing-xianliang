System.register([], function (_export, _context) {
  "use strict";

  var Application, cc;
  _export("Application", void 0);
  return {
    setters: [],
    execute: function () {
      _export("Application", Application = class Application {
        constructor() {
          this.settingsPath = 'src/settings.1fa17.json';
          this.showFPS = false;
        }
        init(engine) {
          cc = engine;
          cc.game.onPostBaseInitDelegate.add(this.onPostInitBase.bind(this));
          cc.game.onPostSubsystemInitDelegate.add(this.onPostSystemInit.bind(this));
        }
        onPostInitBase() {
          // cc.settings.overrideSettings('assets', 'server', '');
          // do custom logic
        }
        onPostSystemInit() {
          // do custom logic
        }
        start() {
          if (cc.sys.isNative) {
            return cc.game.init({
              debugMode: false ? cc.DebugMode.INFO : cc.DebugMode.ERROR,
              settingsPath: this.settingsPath,
              overrideSettings: {
                // assets: {
                //      preloadBundles: [{ bundle: 'main', version: 'xxx' }],
                // }
                profiling: {
                  showFPS: this.showFPS
                }
              }
            }).then(() => cc.game.run());
          } else if (cc.sys.isBrowser) {
            return cc.game.init({
              debugMode: false ? cc.DebugMode.INFO : cc.DebugMode.ERROR,
              settingsPath: this.settingsPath,
              overrideSettings: {
                assets: {
                  preloadBundles: [{
                    bundle: 'minigame'
                  }]
                },
                launch: {
                  launchScene: "db://assets/minigame/H5Start.scene"
                },
                profiling: {
                  showFPS: this.showFPS
                }
              }
            }).then(() => cc.game.run());
          } else {
            return cc.game.init({
              debugMode: false ? cc.DebugMode.INFO : cc.DebugMode.ERROR,
              settingsPath: this.settingsPath,
              overrideSettings: {
                assets: {
                  preloadBundles: [{
                    bundle: 'minigame'
                  }]
                },
                launch: {
                  launchScene: "db://assets/minigame/MiniGameStart.scene"
                },
                profiling: {
                  showFPS: this.showFPS
                }
              }
            }).then(() => cc.game.run());
          }
        }
      });
    }
  };
});