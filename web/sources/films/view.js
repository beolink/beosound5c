/**
 * Films Source Preset — iframe-based ArcList V2 browser
 *
 * Displays the films most recently released on a streaming service, with
 * posters. Uses softarc/films.html with ArcList V2 page views for the
 * description of each film.
 */

const _filmsController = (() => {
    const FILMS_URL = () => window.AppConfig?.filmsServiceUrl || 'http://localhost:8786';

    function sendToIframe(type, data) {
        if (!window.IframeMessenger) return false;
        return IframeMessenger.sendToRoute('menu/films', type, data);
    }

    return {
        get isActive() { return true; },

        updateMetadata() {},

        handleNavEvent(data) {
            return sendToIframe('nav', { data });
        },

        handleButton(button) {
            if (sendToIframe('button', { button })) return true;
            return false;
        },
    };
})();

window.SourcePresets = window.SourcePresets || {};
window.SourcePresets.films = {
    controller: _filmsController,
    item: { title: 'FILMS', path: 'menu/films' },
    after: 'menu/playing',
    view: {
        title: 'FILMS',
        content: '<div id="films-container" style="width:100%;height:100%;"></div>'
    },

    onAdd() {},

    onMount() {
        const container = document.getElementById('films-container');
        if (!container || container.querySelector('iframe')) return;
        const iframe = document.createElement('iframe');
        iframe.id = 'preload-films';
        iframe.src = 'softarc/films.html';
        iframe.style.cssText = 'width:100%;height:100%;border:none;border-radius:8px;box-shadow:0 5px 15px rgba(0,0,0,0.3);';
        container.appendChild(iframe);
        if (window.IframeMessenger) {
            IframeMessenger.registerIframe('menu/films', 'preload-films');
        }
    },

    onRemove() {
        if (window.IframeMessenger) {
            IframeMessenger.unregisterIframe('menu/films');
        }
        const container = document.getElementById('films-container');
        if (container) container.innerHTML = '';
    },
};
