function setCookie(name, val, exp) {
    var d = new Date();
    d.setTime(d.getTime() + (exp*24*60*60*1000)); // expiry in days
    var expires = "expires=" + d.toUTCString();
    document.cookie = name + "=" + val + ";" + expires + ";path=/";
}

function getCookie(name) {
    name += "=";
    var decodedCookie = decodeURIComponent(document.cookie);
    var ca = decodedCookie.split(';');
    for(var i = 0; i < ca.length; i++) {
        var c = ca[i];
        while (c.charAt(0) == ' ') {
            c = c.substring(1);
        }
        if (c.indexOf(name) == 0) {
            return c.substring(name.length, c.length);
        }
    }
    return "";
}

function updateDarkMode(isDark) {
    document.body.classList.toggle("dark", isDark);
    for (let toggle of document.querySelectorAll(".dark-toggle")) {
        toggle.checked = isDark;
    }
    for (let el of document.querySelectorAll(".smarkdown")) {
        el.shadowRoot?.firstChild.classList.toggle("dark", isDark);
    }
}

if (getCookie("darkMode") == 1) {
    updateDarkMode(true);
    setCookie("darkMode", 1, 30);
}

for (let toggle of document.querySelectorAll(".dark-toggle")) {
    toggle.addEventListener("click", function() {
        const isDark = !(getCookie("darkMode") == 1);
        updateDarkMode(isDark);
        setCookie("darkMode", isDark ? 1 : 0, 30);
    });
}

(function() {
    const navbar = document.getElementById("navbar");
    const txt = navbar.getAttribute("data-active");
    if (txt === "") return;
    document.evaluate(`//*[text()='${txt}']`, navbar, null, XPathResult.FIRST_ORDERED_NODE_TYPE, null)
            .singleNodeValue.classList.add("active");
})();
