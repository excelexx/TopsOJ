(function() {
    const TOKEN_KEY = 'zen_session_token';
    const STATE_KEY = 'zen_session_state';
    const DEFAULT_SETTINGS = {
        focus_mode: true,
        mute_notifications: false,
        compact_layout: true,
        reduce_motion: false,
        eligible_only: true,
        hide_solved: false,
        difficulty: 'all',
        mode: 'focus',
        include_tags: [],
        exclude_tags: [],
        exploration: 50,
        allow_images: true,
        exclude_image_only: false,
        require_two_tags: false,
        strict_focus_mode: false,
        variety_protection: 50,
        replay_tutorial: 0,
        exclude_categories: ['AHSME', 'Fermat', 'Pascal', 'Cayley']
    };
    const DEFAULT_STATE = {
        recent_ids: [],
        tags: [],
        streaks: {},
        settings: DEFAULT_SETTINGS
    };

    function safeParse(value) {
        if (!value) return null;
        try {
            return JSON.parse(value);
        } catch (err) {
            return null;
        }
    }

    function normalizeSettings(settings) {
        const merged = Object.assign({}, DEFAULT_SETTINGS, settings || {});
        if (!Array.isArray(merged.include_tags)) merged.include_tags = [];
        if (!Array.isArray(merged.exclude_tags)) merged.exclude_tags = [];
        if (!Array.isArray(merged.exclude_categories)) merged.exclude_categories = [];
        merged.difficulty = String(merged.difficulty || 'all').toLowerCase();
        merged.mode = String(merged.mode || 'focus').toLowerCase();
        merged.exploration = Number.isFinite(Number(merged.exploration))
            ? Number(merged.exploration)
            : DEFAULT_SETTINGS.exploration;
        merged.variety_protection = Number.isFinite(Number(merged.variety_protection))
            ? Number(merged.variety_protection)
            : DEFAULT_SETTINGS.variety_protection;
        merged.replay_tutorial = Number.isFinite(Number(merged.replay_tutorial))
            ? Number(merged.replay_tutorial)
            : DEFAULT_SETTINGS.replay_tutorial;
        merged.allow_images = Boolean(merged.allow_images);
        merged.exclude_image_only = Boolean(merged.exclude_image_only);
        merged.require_two_tags = Boolean(merged.require_two_tags);
        merged.strict_focus_mode = Boolean(merged.strict_focus_mode);
        merged.focus_mode = Boolean(merged.focus_mode);
        merged.mute_notifications = Boolean(merged.mute_notifications);
        merged.compact_layout = Boolean(merged.compact_layout);
        merged.reduce_motion = Boolean(merged.reduce_motion);
        merged.eligible_only = Boolean(merged.eligible_only);
        merged.hide_solved = Boolean(merged.hide_solved);
        return merged;
    }

    function normalizeState(state) {
        const base = Object.assign({}, DEFAULT_STATE, state || {});
        if (!Array.isArray(base.recent_ids)) base.recent_ids = [];
        if (!Array.isArray(base.tags)) base.tags = [];
        if (base.streaks === null || typeof base.streaks !== 'object' || Array.isArray(base.streaks)) {
            base.streaks = {};
        }
        base.settings = normalizeSettings(base.settings);
        return base;
    }

    function loadState() {
        const raw = safeParse(localStorage.getItem(STATE_KEY));
        return normalizeState(raw || {});
    }

    function saveState(state) {
        localStorage.setItem(STATE_KEY, JSON.stringify(normalizeState(state)));
    }

    function getToken() {
        // Mint and persist a session token on first access. The server
        // namespaces zen session state by this opaque id and requires it on
        // every /api/zen/next|submit call; nothing else ever set it, so
        // without this the client sent an empty token and every request 400'd.
        var token = localStorage.getItem(TOKEN_KEY);
        if (!token) {
            token = (window.crypto && window.crypto.randomUUID)
                ? window.crypto.randomUUID()
                : 'zen-' + Date.now() + '-' + Math.random().toString(36).slice(2);
            localStorage.setItem(TOKEN_KEY, token);
        }
        return token;
    }

    function setToken(token) {
        if (!token) {
            localStorage.removeItem(TOKEN_KEY);
            return;
        }
        localStorage.setItem(TOKEN_KEY, String(token));
    }

    function updateState(patch) {
        const merged = Object.assign({}, loadState(), patch || {});
        saveState(merged);
        return merged;
    }

    function clearSession() {
        localStorage.removeItem(TOKEN_KEY);
        localStorage.removeItem(STATE_KEY);
    }

    function getSessionPayload() {
        return {
            session_token: getToken(),
            session_state: loadState()
        };
    }

    function getSettings() {
        return loadState().settings;
    }

    function updateSettings(patch) {
        const state = loadState();
        state.settings = normalizeSettings(Object.assign({}, state.settings, patch || {}));
        saveState(state);
        return state.settings;
    }

    const MAX_RECENT = 200;

    // Record a served problem id so the server's anti-repeat selector won't
    // hand it back again soon. Kept to the newest MAX_RECENT ids.
    function recordRecent(problemId) {
        if (!problemId) return;
        const state = loadState();
        const recent = state.recent_ids.filter(function(id) { return id !== problemId; });
        recent.push(problemId);
        while (recent.length > MAX_RECENT) recent.shift();
        state.recent_ids = recent;
        saveState(state);
    }

    function isZenEndpoint(url) {
        if (!url) return false;
        try {
            const parsed = new URL(url, window.location.origin);
            return parsed.origin === window.location.origin &&
                (parsed.pathname === '/api/zen/next' || parsed.pathname === '/api/zen/submit');
        } catch (err) {
            return false;
        }
    }

    function buildHeaders(existingHeaders, payload) {
        const headers = new Headers(existingHeaders || {});
        if (payload.session_token) {
            headers.set('X-Zen-Session-Token', payload.session_token);
        }
        headers.set('X-Zen-Session-State', JSON.stringify(payload.session_state));
        return headers;
    }

    const originalFetch = window.fetch.bind(window);
    window.fetch = function(input, init) {
        const requestInit = init ? Object.assign({}, init) : {};
        const url = input instanceof Request ? input.url : input;
        if (!isZenEndpoint(url)) {
            return originalFetch(input, requestInit);
        }

        const payload = getSessionPayload();
        requestInit.headers = buildHeaders(
            requestInit.headers || (input instanceof Request ? input.headers : undefined),
            payload
        );

        const method = (requestInit.method || (input instanceof Request ? input.method : 'GET')).toUpperCase();
        if (method !== 'GET' && method !== 'HEAD') {
            let bodyObject = null;
            if (requestInit.body && typeof requestInit.body === 'string') {
                bodyObject = safeParse(requestInit.body);
            } else if (requestInit.body && typeof requestInit.body === 'object' && !(requestInit.body instanceof FormData)) {
                bodyObject = requestInit.body;
            }

            if (bodyObject) {
                bodyObject.session_token = payload.session_token;
                bodyObject.session_state = payload.session_state;
                requestInit.body = JSON.stringify(bodyObject);
                if (!requestInit.headers.has('Content-Type')) {
                    requestInit.headers.set('Content-Type', 'application/json');
                }
            }
        }

        return originalFetch(input, requestInit).then((response) => {
            if (response.status === 401 || response.status === 403) {
                clearSession();
                const next = window.location.pathname + window.location.search;
                window.location.href = `/login-required?next=${encodeURIComponent(next)}`;
            }
            return response;
        });
    };

    window.ZenSession = {
        getToken,
        setToken,
        getState: loadState,
        setState: saveState,
        updateState,
        getSettings,
        updateSettings,
        recordRecent,
        clearSession,
        getSessionPayload
    };
})();
