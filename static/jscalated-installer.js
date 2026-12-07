/* Jeem installer for the JScalated System-page loader.
 * AppsManager flow adapted from JScalated (MIT, Copyright 2026 Samuel Erwin).
 * See THIRD_PARTY_NOTICES.md.
 */
(function (global) {
    "use strict";

    var UPDATE_URL = global.__JEEM_UPDATE_URL__ ||
        "https://jeem.pdyq.fyi/jeem/update.webmanifest";
    var API_ROOT = "http://127.0.0.1/api/v1/";
    var root = document.getElementById("jeem-installer");
    if (root) {
        root.style.display = "block";
        return;
    }

    root = document.createElement("div");
    root.id = "jeem-installer";
    root.innerHTML = [
        "<style>",
        "#jeem-installer{position:fixed;z-index:2147483647;inset:0;overflow:auto;background:#fbf9ff;color:#1c1430;font:13px/1.4 Arial,sans-serif}",
        "#jeem-installer *{box-sizing:border-box}",
        "#jeem-installer .wrap{width:100%;max-width:520px;margin:0 auto;padding:12px}",
        "#jeem-installer .bar{height:5px;background:#6219d6;margin-bottom:12px}",
        "#jeem-installer h1{margin:0 0 8px;font-size:22px;line-height:1.1}",
        "#jeem-installer p{margin:0 0 8px}",
        "#jeem-installer .panel{border:1px solid #ddd4ee;background:#fff;padding:10px;margin-bottom:8px}",
        "#jeem-installer .muted{color:#5e5473}",
        "#jeem-installer button{width:100%;min-height:34px;margin-top:6px;border:1px solid #6219d6;background:#6219d6;color:#fff;font:inherit;font-weight:bold}",
        "#jeem-installer button.secondary{background:transparent;color:#1c1430;border-color:#b6a8d4}",
        "#jeem-installer pre{min-height:84px;max-height:190px;overflow:auto;margin:8px 0 0;padding:8px;background:#1c1430;color:#ede4ff;font:10px/1.45 monospace;white-space:pre-wrap;word-break:break-word}",
        "</style>",
        '<div class="wrap"><div class="bar"></div>',
        "<h1>Install Jeem</h1>",
        '<div class="panel"><p id="jeem-state">Starting the installer…</p>',
        '<p class="muted">Keep this page open until installation finishes.</p>',
        '<button id="jeem-retry" type="button">Retry installation</button>',
        '<button id="jeem-close" class="secondary" type="button">Close</button></div>',
        '<pre id="jeem-log" role="status" aria-live="polite">Starting…</pre></div>'
    ].join("");
    (document.body || document.documentElement).appendChild(root);

    var stateNode = document.getElementById("jeem-state");
    var logNode = document.getElementById("jeem-log");
    var retryNode = document.getElementById("jeem-retry");
    var closeNode = document.getElementById("jeem-close");
    var client = null;
    var busy = false;

    function log(message) {
        logNode.textContent += "\n" + message;
        logNode.scrollTop = logNode.scrollHeight;
        try { console.log("Jeem installer: " + message); } catch (_) {}
    }

    function state(message) {
        stateNode.textContent = message;
    }

    function errorText(error) {
        var value = error && error.value;
        var code = typeof value === "number" ? value :
            (value && typeof value.error === "number" ? value.error : null);
        var names = global.lib_apps && global.lib_apps.AppsServiceError;
        var name = "";
        if (code !== null && names) {
            Object.keys(names).some(function (key) {
                if (names[key] === code) { name = key; return true; }
                return false;
            });
        }
        return [name || (code !== null ? "code " + code : ""),
            error && error.reason, error && error.message].filter(Boolean).join(": ") ||
            String(error);
    }

    function loadScript(url) {
        return new Promise(function (resolve, reject) {
            var script = document.createElement("script");
            var done = false;
            var timer = setTimeout(function () { finish(new Error("Timed out loading " + url)); }, 12000);
            function finish(error) {
                if (done) { return; }
                done = true;
                clearTimeout(timer);
                if (error) { reject(error); } else { resolve(); }
            }
            script.onload = function () { finish(); };
            script.onerror = function () { finish(new Error("Could not load " + url)); };
            script.src = url;
            (document.head || document.documentElement).appendChild(script);
        });
    }

    function loadApi() {
        return ["shared/core.js", "shared/session.js", "apps/service.js"].reduce(function (previous, path) {
            return previous.then(function () { return loadScript(API_ROOT + path); });
        }, Promise.resolve());
    }

    function token() {
        try {
            if (navigator.b2g && navigator.b2g.externalapi &&
                typeof navigator.b2g.externalapi.getToken === "function") {
                return Promise.resolve(navigator.b2g.externalapi.getToken());
            }
        } catch (_) {}
        return Promise.resolve("secrettoken");
    }

    function callUrlMethod(manager, method, url) {
        var address = new URL(String(url)).href;
        var request = method === "installPackage" ?
            ["InstallPackageRequest", "updateUrl"] :
            ["CheckForUpdateRequest", "updateUrl"];
        var codec = manager.wrapper_payload_message && manager.wrapper_payload_message[request[0]];
        function accepts(value) {
            if (!codec || typeof codec.encode !== "function") { return false; }
            var payload = {};
            payload[request[1]] = value;
            if (method === "checkForUpdate") { payload.appsOption = { autoInstall: false }; }
            try { codec.encode(payload); return true; } catch (_) { return false; }
        }
        function call(value) {
            return Promise.resolve().then(function () {
                return manager[method](value);
            });
        }
        var first = codec && !accepts(address) && accepts(new URL(address)) ?
            new URL(address) : address;
        return call(first).catch(function (error) {
            var message = String((error && error.message) || error || "");
            if (typeof first === "string" &&
                /Expected\s+URL\s*,\s*(?:bug\s+|but\s+)?got\s+string/i.test(message)) {
                return call(new URL(address));
            }
            if (typeof first !== "string" &&
                /Expected\s+string\s*,\s*(?:bug\s+|but\s+)?got\s+(?:object|URL)/i.test(message)) {
                return call(address);
            }
            throw error;
        });
    }

    function connect() {
        if (client && client.manager) { return Promise.resolve(client.manager); }
        log("Loading the AppsManager client…");
        return loadApi().then(token).then(function (sessionToken) {
            return new Promise(function (resolve, reject) {
                var done = false;
                var timer = setTimeout(function () {
                    if (!done) { done = true; reject(new Error("AppsManager connection timed out.")); }
                }, 12000);
                var session;
                var sessionState = {
                    onsessionconnected: function () {
                        global.lib_apps.AppsManager.get(session).then(function (manager) {
                            if (done) { return; }
                            done = true;
                            clearTimeout(timer);
                            client.manager = manager;
                            ["APP_INSTALLING_EVENT", "APP_INSTALLED_EVENT",
                                "APP_DOWNLOAD_FAILED_EVENT", "APP_UPDATING_EVENT",
                                "APP_UPDATED_EVENT"].forEach(function (name) {
                                if (manager[name] === undefined || !manager.addEventListener) { return; }
                                manager.addEventListener(manager[name], function (event) {
                                    if (name === "APP_DOWNLOAD_FAILED_EVENT") {
                                        log("Download failed: " + errorText(event));
                                    } else {
                                        log(name.replace(/_EVENT$/, ""));
                                    }
                                });
                            });
                            log("Connected to AppsManager.");
                            resolve(manager);
                        }, function (error) {
                            if (!done) { done = true; clearTimeout(timer); reject(error); }
                        });
                    },
                    onsessiondisconnected: function () {
                        if (client) { client.manager = null; }
                        log("AppsManager disconnected.");
                    }
                };
                try {
                    session = new global.lib_session.Session();
                    client.session = session;
                    session.open("websocket", "localhost", sessionToken || "secrettoken", sessionState, true);
                } catch (error) {
                    done = true;
                    clearTimeout(timer);
                    reject(error);
                }
            });
        });
    }

    function start() {
        if (busy) { return; }
        busy = true;
        retryNode.disabled = true;
        state("Connecting to AppsManager…");
        log("Update URL: " + UPDATE_URL);
        connect().then(function (manager) {
            log("Installing from " + UPDATE_URL);
            state("Installing Jeem…");
            return callUrlMethod(manager, "installPackage", UPDATE_URL);
        }).then(function () {
            state("Jeem is installed. Open it from the app list.");
            log("Install finished.");
        }).catch(function (error) {
            var detail = errorText(error);
            state("Install failed. See the log below.");
            log("Install failed: " + detail);
            if (/REINSTALL_FORBIDDEN/i.test(detail)) {
                log("Jeem is already installed, or that update URL belongs to another app.");
            }
            if (/INVALID_(APP_NAME|ORIGIN)/i.test(detail)) {
                log("The update manifest and package manifest disagree.");
            }
            if (/INVALID_SIGNATURE/i.test(detail)) {
                log("This firmware rejected the test signature.");
            }
        }).then(function () {
            busy = false;
            retryNode.disabled = false;
        });
    }

    client = {
        manager: null,
        session: null
    };
    retryNode.onclick = start;
    closeNode.onclick = function () { root.style.display = "none"; };
    start();
}(window));
