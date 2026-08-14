// Commands the AoPS wiki uses that KaTeX has no built-in definition for.
var KATEX_MACROS = {
  // KaTeX has no \overparen or \wideparen, so build the arc from \overset.
  "\\overarc": "\\overset{\\frown}{#1}",
};

function renderLatex() {
  var katexElements = document.querySelectorAll('span[class^="katex--"]');
  var len = katexElements.length;
  if (len > 0) {
    for (var i = len - 1; i >= 0; i--) {
      var currElement = katexElements[i];
      var katexDefinition = currElement.textContent;
      try {
        var katexHTML = katex.renderToString(katexDefinition, {
          displayMode: currElement.classList.contains("katex--display"),
          // Render an unsupported command as red inline text instead of
          // throwing, so one bad expression cannot abort the whole loop
          // and leave the rest of the page unrendered.
          throwOnError: false,
          // Statements are scraped third-party LaTeX; strict mode only
          // warns about things we cannot fix at the source.
          strict: false,
          macros: KATEX_MACROS,
        });
        currElement.insertAdjacentHTML("beforebegin", katexHTML);
        currElement.remove();
      } catch (err) {
        console.error(err);
      }
    }
  }
}
