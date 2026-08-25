// Copy-to-clipboard for a freshly minted team join code.
//
// The plaintext is shown exactly once -- only a digest is stored -- so the
// difference between a captain who selects it cleanly and one who grabs a
// stray space is the difference between their teammates getting in and not.
document.querySelectorAll(".js-copy-join-code").forEach(function (button) {
    button.addEventListener("click", function () {
        var code = button.getAttribute("data-code") || "";
        var done = function () {
            var original = button.textContent;
            button.textContent = "Copied";
            setTimeout(function () { button.textContent = original; }, 2000);
        };
        if (navigator.clipboard && navigator.clipboard.writeText) {
            navigator.clipboard.writeText(code).then(done, function () {
                // Clipboard access can be refused (insecure context, denied
                // permission). Selecting the code is still better than nothing.
                selectCode();
            });
        } else {
            selectCode();
        }
        function selectCode() {
            var value = button.parentElement.querySelector(".join-code__value");
            if (!value) return;
            var range = document.createRange();
            range.selectNodeContents(value);
            var selection = window.getSelection();
            selection.removeAllRanges();
            selection.addRange(range);
        }
    });
});
