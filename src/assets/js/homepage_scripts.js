/*!
* Start Bootstrap - Modern Business v5.0.7 (https://startbootstrap.com/template-overviews/modern-business)
* Copyright 2013-2023 Start Bootstrap
* Licensed under MIT (https://github.com/StartBootstrap/startbootstrap-modern-business/blob/master/LICENSE)
*/

// Hero "TopsOJ is a …" rotating line. Falls back to a static phrase for
// users who prefer reduced motion (the blinking cursor is hidden in CSS).
(function () {
    var texts = [
        "robust practice platform.",
        "supportive community of problem solvers.",
        "host of original math contests.",
        "better way to improve."
    ];

    var el = document.getElementById("typingText");
    if (!el) return;

    if (window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches) {
        el.textContent = texts[0];
        return;
    }

    var currentWord = 0;
    var currentLetter = 0;
    var direction = 1; // 1 = typing, -1 = deleting, 0 = pausing
    var delay = 0;
    var reverse = false;

    setInterval(function () {
        currentLetter += direction;
        if (direction === 0) {
            if (--delay <= 0) {
                direction = reverse ? 1 : -1;
            }
        } else if (currentLetter === texts[currentWord].length) {
            direction = 0;
            delay = 12;
            reverse = false;
        } else if (currentLetter === 0) {
            direction = 0;
            delay = 8;
            reverse = true;
            currentWord = (currentWord + 1) % texts.length;
        }
        el.textContent = texts[currentWord].substring(0, currentLetter);
    }, 75);
})();
