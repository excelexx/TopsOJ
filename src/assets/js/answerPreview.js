// Live LaTeX preview for free-response answer boxes.
//
// On contests whose answers are values rather than labels, a solver may type
// "1/2", "\frac{1}{2}" or "0.5" and all three are accepted -- the comparison
// happens in services/math_answers.py. What the solver cannot tell from a
// plain text input is whether the expression they typed says what they meant:
// "1/2x" is ambiguous on the page and unambiguous to the parser. This renders
// what they typed, as they type it, so the two agree before they submit.
//
// The preview is informational only. It never blocks submission and never
// changes the value sent to the server -- a solver whose answer will not
// render is still free to submit it.
(function () {
  "use strict";

  // Long enough for any real answer; a cheap guard against pasting a novel
  // into the box and asking KaTeX to lay it out on every keystroke.
  var MAX_LENGTH = 256;
  var DEBOUNCE_MS = 120;

  function isBlank(value) {
    return !value || !value.trim();
  }

  // Solvers paste answers straight out of a problem statement, delimiters and
  // all. Rendering "$x$" literally would show the dollar signs, so strip one
  // matched pair before handing the body to KaTeX.
  function stripDelimiters(text) {
    var trimmed = text.trim();
    var pairs = [
      ["$$", "$$"],
      ["$", "$"],
      ["\\(", "\\)"],
      ["\\[", "\\]"],
    ];
    for (var i = 0; i < pairs.length; i++) {
      var open = pairs[i][0];
      var close = pairs[i][1];
      if (
        trimmed.length >= open.length + close.length &&
        trimmed.slice(0, open.length) === open &&
        trimmed.slice(-close.length) === close
      ) {
        return trimmed.slice(open.length, trimmed.length - close.length).trim();
      }
    }
    return trimmed;
  }

  function render(input, preview) {
    var raw = input.value;
    if (isBlank(raw)) {
      preview.textContent = "";
      preview.classList.remove("answer-preview--filled");
      return;
    }
    preview.classList.add("answer-preview--filled");
    if (raw.length > MAX_LENGTH) {
      preview.textContent = "Answer is too long to preview.";
      return;
    }
    if (typeof katex === "undefined") {
      return; // KaTeX not loaded on this page; leave the box empty.
    }
    try {
      preview.innerHTML = katex.renderToString(stripDelimiters(raw), {
        displayMode: false,
        // A half-typed expression ("\frac{1}{" mid-keystroke) is the normal
        // state of this box, not an error worth shouting about. Let KaTeX
        // render what it can in red and keep going.
        throwOnError: false,
        strict: false,
      });
    } catch (err) {
      // renderToString can still throw on input KaTeX cannot even scan.
      // Showing the raw text is more useful than showing nothing.
      preview.textContent = raw;
    }
  }

  function attach(input) {
    var preview = document.createElement("div");
    preview.className = "answer-preview";
    preview.setAttribute("aria-live", "polite");
    preview.setAttribute("aria-label", "Preview of your answer");
    input.insertAdjacentElement("afterend", preview);

    var timer = null;
    function schedule() {
      if (timer) {
        window.clearTimeout(timer);
      }
      timer = window.setTimeout(function () {
        render(input, preview);
      }, DEBOUNCE_MS);
    }
    input.addEventListener("input", schedule);
    // Browsers restore the previous value on back-navigation without firing
    // an input event, so render once on load too.
    render(input, preview);
  }

  document.addEventListener("DOMContentLoaded", function () {
    var inputs = document.querySelectorAll("[data-answer-preview]");
    for (var i = 0; i < inputs.length; i++) {
      attach(inputs[i]);
    }
  });
})();
