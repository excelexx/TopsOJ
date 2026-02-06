(function() {
    const TOKEN_KEY = 'zen_session_token';
    const STATE_KEY = 'zen_session_state';
    const DEFAULT_STATE = {
        recent_ids: [],
        tags: [],
        streaks: {}
    };

    function safeParse(value) {
        if (!value) return null;
        try {
            return JSON.parse(value);
        } catch (err) {
            return null;
        }
    }

    function normalizeState(state) {
        const base = Object.assign({}, DEFAULT_STATE, state || {});
        if (!Array.isArray(base.recent_ids)) base.recent_ids = [];
        if (!Array.isArray(base.tags)) base.tags = [];
        if (base.streaks === null || typeof base.streaks !== 'object' || Array.isArray(base.streaks)) {
            base.streaks = {};
        }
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
        return localStorage.getItem(TOKEN_KEY) || '';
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

    function isZenEndpoint(url) {
        if (!url) return false;
        try {
            const parsed = new URL(url, window.location.origin);
            return parsed.pathname === '/api/zen/next' || parsed.pathname === '/api/zen/submit';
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

        return originalFetch(input, requestInit);
    };

    window.ZenSession = {
        getToken,
        setToken,
        getState: loadState,
        setState: saveState,
        updateState,
        clearSession,
        getSessionPayload
    };
})();
