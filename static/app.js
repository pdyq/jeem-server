/* Jeem sideload relay UI. */
(function () {
    'use strict';

    var config = null;
    var selected = null;
    var staged = null;
    var busy = false;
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

    function setSoftkeys(left, center, right, centerDisabled, rightDisabled) {
        text('soft-left', left);
        text('soft-center', center);
        text('soft-right', right);
        byId('soft-left').disabled = false;
        byId('soft-center').disabled = !!centerDisabled;
        byId('soft-right').disabled = !!rightDisabled;
    }

    function configureSoftkeys() {
        if (isKaiOS) {
            var ready = config && config.jeem && config.jeem.available;
            setSoftkeys('Back', ready ? 'Install' : 'Download', 'Reload', false, false);
            return;
        }
        var center = selected ? (busy ? 'Staging' : 'Stage') : 'Choose ZIP';
        setSoftkeys('Clear', center, 'Copy code', busy, !staged);
    }

    function applyMode() {
        document.body.classList.remove('booting');
        document.body.classList.toggle('is-kaios', isKaiOS);
        document.body.classList.toggle('is-desktop', !isKaiOS);
        byId('kaios-panel').hidden = !isKaiOS;
        byId('desktop-panel').hidden = isKaiOS;
        configureSoftkeys();
    }

    function setServerState(message, kind) {
        var pill = byId('server-pill');
        if (pill) {
            pill.classList.remove('is-online', 'is-offline');
            if (kind) pill.classList.add('is-' + kind);
        }
        text('server-state', message);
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
            var lan = data.lan || {};
            var address = lan.url || data.base_url || location.origin;
            var port = lan.port || 8002;
            var jeem = data.jeem || { available: false };
            setServerState(isKaiOS ? 'Online' : ('Online · ' + (lan.ip || 'local') + ':' + port), 'online');
            text('phone-port', String(port));
            text('kaios-server', (lan.ip || 'local') + ':' + port);
            text('kaios-version', jeem.available ? ('Jeem ' + jeem.version) : 'Jeem release unavailable');
            var download = byId('download-jeem');
            if (download) download.href = jeem.package_url || '/jeem/application.zip';
            if (isKaiOS) {
                text('kaios-copy', jeem.available
                    ? 'Use the phone installer to add Jeem, then open its Remote tab to sideload a package.'
                    : 'The Jeem package is not available on this server yet.');
                if (!jeem.available) setStatus('kaios-status', 'This server has no Jeem release package.', 'bad');
                configureSoftkeys();
            }
            if (data.base_url && !address) text('phone-address', data.base_url);
            return data;
        }).catch(function (error) {
            if (timer) clearTimeout(timer);
            setServerState('Offline', 'offline');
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
        text('drop-sub', 'or click to browse · max 100 MiB');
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
        byId('dropzone').classList.add('has-file');
        dropTitle(file);
        setStatus('status', '', '');
        byId('stage').disabled = false;
        hideResult();
        configureSoftkeys();
    }

    function clearAll() {
        selected = null;
        staged = null;
        var input = byId('package');
        if (input) input.value = '';
        emptyDrop();
        setStatus('status', '', '');
        byId('stage').disabled = true;
        hideResult();
        configureSoftkeys();
    }

    function hideResult() {
        var empty = byId('result-empty');
        var ready = byId('result-ready');
        if (empty) empty.hidden = false;
        if (ready) ready.hidden = true;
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
        configureSoftkeys();
    }

    function stagePackage() {
        if (busy) return;
        if (!selected) {
            byId('package').click();
            return;
        }
        busy = true;
        byId('stage').disabled = true;
        setStatus('status', 'Uploading and staging ' + selected.name + '…', '');
        configureSoftkeys();
        fetch('/api/stage', {
            method: 'POST',
            headers: { 'Content-Type': 'application/zip' },
            body: selected
        }).then(function (response) {
            return response.json().catch(function () { return {}; }).then(function (data) {
                if (!response.ok) throw new Error(data.error || ('HTTP ' + response.status));
                return data;
            });
        }).then(function (data) {
            renderResult(data);
            toast('Package staged');
        }).catch(function (error) {
            setStatus('status', error && error.message || 'Could not stage the package.', 'bad');
            toast('Staging failed');
        }).then(function () {
            busy = false;
            byId('stage').disabled = !selected;
            configureSoftkeys();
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

    function installJeem() {
        var jeem = config && config.jeem;
        if (!jeem || !jeem.available) {
            setStatus('kaios-status', 'This server has no Jeem release package.', 'bad');
            return;
        }
        var url = jeem.update_url || '/jeem/update.webmanifest';
        setStatus('kaios-status', 'Starting the phone installer…', '');
        // Firefox OS/KaiOS package install is the escalated install path.
        if (navigator.mozApps && typeof navigator.mozApps.installPackage === 'function') {
            var request;
            try {
                request = navigator.mozApps.installPackage(url);
            } catch (error) {
                setStatus('kaios-status', 'Install failed: ' + (error && error.message || error), 'bad');
                return;
            }
            if (!request) {
                setStatus('kaios-status', 'The installer did not start.', 'bad');
                return;
            }
            request.onsuccess = function () {
                setStatus('kaios-status', 'Jeem is installing. Open it from the app list.', 'good');
                toast('Jeem is installing');
            };
            request.onerror = function () {
                var detail = request.error && (request.error.name || request.error.message);
                setStatus('kaios-status', 'Install failed: ' + (detail || 'unknown error'), 'bad');
            };
            return;
        }
        setStatus('kaios-status', 'This browser cannot start the package installer. Use the download link.', 'bad');
    }

    function softLeft() {
        if (isKaiOS) {
            history.back();
        } else {
            clearAll();
        }
    }

    function softCenter() {
        if (isKaiOS) {
            installJeem();
        } else {
            stagePackage();
        }
    }

    function softRight() {
        if (isKaiOS) {
            location.reload();
        } else if (staged) {
            copyStaged('code-value');
        } else {
            toast('Stage a package first');
        }
    }

    function wire() {
        var input = byId('package');
        var zone = byId('dropzone');
        var stage = byId('stage');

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
        byId('reset').addEventListener('click', clearAll);
        byId('soft-left').addEventListener('click', softLeft);
        byId('soft-center').addEventListener('click', softCenter);
        byId('soft-right').addEventListener('click', softRight);
        byId('install-jeem').addEventListener('click', installJeem);
        byId('download-jeem').addEventListener('click', function (event) {
            if (!config || !config.jeem || !config.jeem.available) {
                event.preventDefault();
                toast('Jeem release unavailable');
            }
        });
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
