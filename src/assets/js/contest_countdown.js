/* Live countdown for the contest promotion.
 *
 * Only loaded when contest_promo.PROMO["starts_at_iso"] is set, so the absence
 * of a date costs nothing. The start time carries a UTC offset, so every
 * visitor counts down to the same instant regardless of their local timezone.
 */
(function () {
  "use strict";

  var root = document.getElementById("promoCountdown");
  if (!root) return;

  var target = Date.parse(root.dataset.starts);
  if (isNaN(target)) return; // malformed date: leave the placeholders alone

  var cells = {};
  root.querySelectorAll("[data-unit]").forEach(function (node) {
    cells[node.dataset.unit] = node;
  });

  function pad(value) {
    return value < 10 ? "0" + value : String(value);
  }

  function render() {
    var remaining = target - Date.now();

    if (remaining <= 0) {
      root.textContent = "The contest has started.";
      return false;
    }

    var minutes = Math.floor(remaining / 60000);
    var hours = Math.floor(minutes / 60);
    var days = Math.floor(hours / 24);

    if (cells.days) cells.days.textContent = String(days);
    if (cells.hours) cells.hours.textContent = pad(hours % 24);
    if (cells.minutes) cells.minutes.textContent = pad(minutes % 60);
    return true;
  }

  if (render()) {
    // Minute resolution is all the display shows, so tick once a minute.
    var timer = setInterval(function () {
      if (!render()) clearInterval(timer);
    }, 60000);
  }
})();
