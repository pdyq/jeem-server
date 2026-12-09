/* Jeem sideload relay UI. */
(function () {
    'use strict';

    var config = null;
    var selected = null;
    var staged = null;
    var busy = false;
    var pollTimer = null;
    var isKaiOS = detectKaiOS();

    function byId(id) {
        return document.getElementById(id);
    }

    function detectKaiOS() {
        var ua = navigator.userAgent || '';
        if (/KaiOS|KAIOS/i.test(ua)) return true;
        var small = Math.min(window.screen.width || 999, window.screen.height || 999) <= 320;
        return small && /Mobile/i.test(ua) && /Firefox/i.test(ua);
    }

    function text(id, value) {
        var node = byId(id);
        if (node) node.textContent = value;
    }

    function formatBytes(bytes) {
        if (!bytes && bytes !== 0) return '';
        if (bytes < 1024) return bytes + ' B';
        if (bytes < 1024 * 1024) return (bytes / 1024).toFixed(1) + ' KB';
        return (bytes / (1024 * 1024)).toFixed(1) + ' MB';
    }

    function toast(message) {
        var node = byId('toast');
        if (!node) return;
        node.textContent = message;
        node.hidden = false;
        clearTimeout(node.timer);
        node.timer = setTimeout(function () {
            node.hidden = true;
        }, 2600);
    }

    function setStatus(id, message, kind) {
        var node = byId(id);
        if (!node) return;
        node.textContent = message || '';
        node.className = 'status' + (kind ? ' is-' + kind : '');
    }

    function stagingDisabled() {
        return !!(config && config.staging === false);
    }

    function tokenValue() {
        var input = byId('stage-token');
        return input ? String(input.value || '').trim() : '';
    }

    function storedToken() {
        try {
            return window.localStorage.getItem('jeem-stage-token') || '';
        } catch (_) {
            return '';
        }
    }

    function rememberToken(value) {
        try {
            window.localStorage.setItem('jeem-stage-token', value);
        } catch (_) {
            /* Storage is optional. */
        }
    }

    function showTokenField() {
        var field = byId('token-field');
        var input = byId('stage-token');
        if (!field || !input) return;
        field.hidden = false;
        if (!input.value) input.value = storedToken();
    }

    function applyMode() {
        document.body.classList.remove('booting');
        document.body.classList.toggle('is-kaios', isKaiOS);
        document.body.classList.toggle('is-desktop', !isKaiOS);
        var kaios = byId('kaios-panel');
        var desktop = byId('desktop-panel');
        var selfhost = byId('selfhost-panel');
        var disabled = stagingDisabled();
        if (kaios) kaios.hidden = !isKaiOS;
        if (desktop) desktop.hidden = isKaiOS || disabled || config === null;
        if (selfhost) selfhost.hidden = isKaiOS || !disabled;
    }

    function loadConfig() {
        var controller = typeof AbortController === 'function' ? new AbortController() : null;
        var timer = controller ? setTimeout(function () { controller.abort(); }, 8000) : null;
        return fetch('/api/config', {
            cache: 'no-store',
            signal: controller ? controller.signal : undefined
        }).then(function (response) {
            if (!response.ok) throw new Error('HTTP ' + response.status);
            return response.json();
        }).then(function (data) {
            if (timer) clearTimeout(timer);
            config = data;
            applyMode();
            if (data.staging && data.requires_token) showTokenField();
            var lan = data.lan || {};
            var address = lan.url || data.base_url || location.origin;
            var port = lan.port || 8002;
            var jeem = data.jeem || { available: false };
            text('phone-port', String(port));
            if (isKaiOS) {
                text('kaios-copy', jeem.available
                    ? 'Add the app to this phone.'
                    : 'The Jeem package is not available on this server yet.');
                if (!jeem.available) setStatus('kaios-status', 'This server has no Jeem release package.', 'bad');
            }
            if (data.base_url && !address) text('phone-address', data.base_url);
            return data;
        }).catch(function (error) {
            if (timer) clearTimeout(timer);
            if (!config) config = { staging: true };
            applyMode();
            setStatus('status', 'Could not reach the Jeem server: ' + (error && error.message || error), 'bad');
            if (isKaiOS) setStatus('kaios-status', 'Could not reach the Jeem server.', 'bad');
        });
    }

    function dropTitle(file) {
        text('drop-title', file.name);
        text('drop-sub', formatBytes(file.size) + ' · ready to stage');
        text('file-size', formatBytes(file.size));
    }

    function emptyDrop() {
        text('drop-title', 'Drop a ZIP here');
        text('drop-sub', 'or click to browse · max 32 MiB');
        text('file-size', 'No file');
        var zone = byId('dropzone');
        if (zone) zone.classList.remove('has-file');
    }

    function setFile(file) {
        if (!file) return;
        var max = config && config.max_upload ? config.max_upload : 100 * 1024 * 1024;
        if (!/\.zip$/i.test(file.name)) {
            setStatus('status', 'Choose a .zip package.', 'bad');
            toast('Choose a .zip package');
            return;
        }
        if (file.size > max) {
            setStatus('status', 'That ZIP is larger than ' + formatBytes(max) + '.', 'bad');
            toast('ZIP is too large');
            return;
        }
        selected = file;
        staged = null;
        var zone = byId('dropzone');
        var stageButton = byId('stage');
        if (zone) zone.classList.add('has-file');
        dropTitle(file);
        setStatus('status', '', '');
        if (stageButton) stageButton.disabled = false;
        hideResult();
    }

    function clearAll() {
        selected = null;
        staged = null;
        var input = byId('package');
        if (input) input.value = '';
        emptyDrop();
        setStatus('status', '', '');
        var stageButton = byId('stage');
        if (stageButton) stageButton.disabled = true;
        hideResult();
    }

    function hideResult() {
        stopPolling();
        var empty = byId('result-empty');
        var ready = byId('result-ready');
        if (empty) empty.hidden = false;
        if (ready) ready.hidden = true;
    }

    function stopPolling() {
        if (pollTimer) clearInterval(pollTimer);
        pollTimer = null;
    }

    function markDelivered() {
        stopPolling();
        staged = null;
        text('result-badge', 'Used');
        text('result-title', 'Code used');
        text('code', '----');
        text('code-value', '—');
        text('phone-address', '—');
        text('phone-ip', '—');
        text('phone-port', '—');
        text('result-meta', 'The package was delivered, so the code is spent. Stage another ZIP for a new code.');
        setStatus('status', 'Code delivered and closed.', 'good');
    }

    function startPolling(code) {
        stopPolling();
        if (!code) return;
        pollTimer = setInterval(function () {
            fetch('/api/apps/' + code, { cache: 'no-store' })
                .then(function (response) {
                    if (response.status === 404) markDelivered();
                })
                .catch(function () { /* Keep polling while the server is reachable. */ });
        }, 4000);
    }

    function parseAddress(data) {
        if (data.base_url) return String(data.base_url).replace(/\/+$/, '');
        if (data.update_url) {
            try {
                return new URL(data.update_url).origin;
            } catch (_) { /* Fall through. */ }
        }
        var host = data.lan_ip || '127.0.0.1';
        var port = data.port || 8002;
        return 'http://' + host + ':' + port;
    }

    function renderResult(data) {
        staged = data;
        var address = parseAddress(data);
        var port = data.port || (config && config.lan && config.lan.port) || 8002;
        text('result-title', (data.name || 'Package') + ' is ready');
        text('result-badge', data.signed ? 'Signed' : 'Test signed');
        text('code', data.code || '----');
        text('code-value', data.code || '—');
        text('phone-address', address);
        text('phone-ip', data.lan_ip || (config && config.lan && config.lan.ip) || '—');
        text('phone-port', String(port));
        var ttl = data.expires_in || (config && config.ttl) || 600;
        var minutes = Math.max(1, Math.round(ttl / 60));
        text('result-meta', (data.name || 'Package') + ' v' + (data.version || '?') +
            ' · ' + formatBytes(data.size) + ' · code expires in ' + minutes + ' min');
        byId('result-empty').hidden = true;
        byId('result-ready').hidden = false;
        setStatus('status', 'Staged. Enter the code on the phone.', 'good');
        startPolling(data.code);
    }

    function stagePackage() {
        if (busy) return;
        if (!selected) {
            var picker = byId('package');
            if (picker) picker.click();
            return;
        }
        var token = tokenValue();
        if (config && config.requires_token && !token) {
            showTokenField();
            setStatus('status', 'Enter the access token for this server.', 'bad');
            return;
        }
        busy = true;
        var stageButton = byId('stage');
        if (stageButton) stageButton.disabled = true;
        setStatus('status', 'Uploading and staging ' + selected.name + '…', '');
        var headers = { 'Content-Type': 'application/zip' };
        if (token) headers.Authorization = 'Bearer ' + token;
        fetch('/api/stage', {
            method: 'POST',
            headers: headers,
            body: selected
        }).then(function (response) {
            return response.json().catch(function () { return {}; }).then(function (data) {
                if (!response.ok) throw new Error(data.error || ('HTTP ' + response.status));
                return data;
            });
        }).then(function (data) {
            if (token) rememberToken(token);
            renderResult(data);
            toast('Package staged');
        }).catch(function (error) {
            setStatus('status', error && error.message || 'Could not stage the package.', 'bad');
            toast('Staging failed');
        }).then(function () {
            busy = false;
            var button = byId('stage');
            if (button) button.disabled = !selected;
        });
    }

    function copyText(value, label) {
        if (!value) {
            toast('Nothing to copy yet');
            return;
        }
        function fallback() {
            var input = document.createElement('textarea');
            input.value = value;
            input.setAttribute('readonly', '');
            input.style.position = 'fixed';
            input.style.opacity = '0';
            document.body.appendChild(input);
            input.select();
            try {
                document.execCommand('copy');
                toast(label + ' copied');
            } catch (_) {
                toast('Could not copy ' + label.toLowerCase());
            }
            document.body.removeChild(input);
        }
        if (navigator.clipboard && navigator.clipboard.writeText) {
            navigator.clipboard.writeText(value).then(function () {
                toast(label + ' copied');
            }, fallback);
        } else {
            fallback();
        }
    }

    function copyStaged(field) {
        if (!staged) {
            toast('Stage a package first');
            return;
        }
        if (field === 'phone-address') {
            copyText(parseAddress(staged), 'Address');
        } else {
            copyText(staged.code, 'Code');
        }
    }

    function stageJscalated(updateUrl) {
        setStatus('kaios-status', 'Preparing the JScalated installer…', '');
        fetch('/jscalated-installer.js?v=20261207g', { cache: 'no-store' }).then(function (response) {
            if (!response.ok) throw new Error('HTTP ' + response.status);
            return response.text();
        }).then(function (source) {
            if (!source || /<\/script/i.test(source)) {
                throw new Error('The installer payload is invalid.');
            }
            var prelude = 'window.__JEEM_UPDATE_URL__=' + JSON.stringify(updateUrl) + ';\n';
            var payload = '<script>' + prelude + source + '<' + '/script>';
            window.name = payload;
            if (window.name.length !== payload.length) {
                throw new Error('The browser did not retain the complete loader.');
            }
            byId('kaios-install-view').hidden = true;
            byId('kaios-exploit').hidden = false;
            byId('open-system').href = 'http://system.localhost/proxy.html';
            setStatus('exploit-status', 'Loader ready.', 'good');
        }).catch(function (error) {
            setStatus('kaios-status', 'Could not prepare the installer: ' +
                (error && error.message || error), 'bad');
        });
    }

    function installJeem() {
        var jeem = config && config.jeem;
        if (!jeem || !jeem.available) {
            setStatus('kaios-status', 'This server has no Jeem release package.', 'bad');
            return;
        }
        var updateUrl = jeem.update_url || '/jeem/update.webmanifest';
        var apps = null;
        try {
            apps = navigator.mozApps;
        } catch (_) {
            apps = null;
        }
        if (!apps || typeof apps.installPackage !== 'function') {
            stageJscalated(updateUrl);
            return;
        }
        var request;
        try {
            request = apps.installPackage(updateUrl);
        } catch (_) {
            stageJscalated(updateUrl);
            return;
        }
        if (!request) {
            stageJscalated(updateUrl);
            return;
        }
        setStatus('kaios-status', 'Opening the installer…', '');
        request.onsuccess = function () {
            setStatus('kaios-status', 'Jeem is installing. Open it from the app list.', 'good');
        };
        request.onerror = function () {
            stageJscalated(updateUrl);
        };
    }

    function wire() {
        var input = byId('package');
        var zone = byId('dropzone');
        var stage = byId('stage');
        var install = byId('install-jeem');
        var reset = byId('reset');

        if (install) install.addEventListener('click', installJeem);
        if (reset) reset.addEventListener('click', clearAll);

        if (zone && input && stage) {
            zone.addEventListener('click', function () { input.click(); });
            zone.addEventListener('keydown', function (event) {
                if (event.key === 'Enter' || event.key === ' ') {
                    event.preventDefault();
                    input.click();
                }
            });
            input.addEventListener('change', function () {
                setFile(input.files && input.files[0]);
                input.value = '';
            });
            ['dragenter', 'dragover'].forEach(function (name) {
                zone.addEventListener(name, function (event) {
                    event.preventDefault();
                    zone.classList.add('is-drag');
                });
            });
            ['dragleave', 'drop'].forEach(function (name) {
                zone.addEventListener(name, function (event) {
                    event.preventDefault();
                    zone.classList.remove('is-drag');
                });
            });
            zone.addEventListener('drop', function (event) {
                var files = event.dataTransfer && event.dataTransfer.files;
                if (files && files.length) setFile(files[0]);
            });
            stage.addEventListener('click', stagePackage);
        }

        Array.prototype.forEach.call(document.querySelectorAll('[data-copy]'), function (button) {
            button.addEventListener('click', function () {
                copyStaged(button.getAttribute('data-copy'));
            });
        });
        document.addEventListener('keydown', function (event) {
            if (event.altKey || event.ctrlKey || event.metaKey) return;
            if (event.key === 'Escape' && !isKaiOS) {
                clearAll();
            }
        });
        window.addEventListener('keydown', function (event) {
            if (!(event.ctrlKey || event.metaKey) || event.key !== 'Enter') return;
            if (!isKaiOS) {
                event.preventDefault();
                stagePackage();
            }
        });
    }

    function init() {
        applyMode();
        wire();
        loadConfig();
    }

    if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init);
    else init();
}());
