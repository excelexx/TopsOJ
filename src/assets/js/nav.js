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
    // The inline head script marks <html> so the page never paints light
    // first; keep the two in step or a later reload flashes the wrong theme.
    document.documentElement.classList.toggle("dark", isDark);
    for (let toggle of document.querySelectorAll(".dark-toggle")) {
        toggle.checked = isDark;
    }
    for (let el of document.querySelectorAll(".smarkdown")) {
        el.shadowRoot?.firstChild.classList.toggle("dark", isDark);
    }
}

// The theme is already applied by the inline script in the document head.
// All this has to do is sync the switches and refresh the cookie -- and it
// must read the applied state, not the cookie: with no cookie set we follow
// the operating system, and deriving "currently dark" from an absent cookie
// made the first click on a system-dark page a no-op.
function darkModeIsOn() {
    return document.documentElement.classList.contains("dark") ||
           document.body.classList.contains("dark");
}

updateDarkMode(darkModeIsOn());
if (getCookie("darkMode") == 1) {
    setCookie("darkMode", 1, 30);
}

for (let toggle of document.querySelectorAll(".dark-toggle")) {
    toggle.addEventListener("click", function() {
        const isDark = !darkModeIsOn();
        updateDarkMode(isDark);
        setCookie("darkMode", isDark ? 1 : 0, 30);
    });
}

(function() {
    const navbar = document.getElementById("navbar");
    if (!navbar) return;
    const label = (navbar.getAttribute("data-active") || "").trim();
    const links = navbar.querySelectorAll("a.nav-link");
    let selected = false;
    for (const link of links) {
        const active = !selected && !!label && link.textContent.trim() === label;
        link.classList.toggle("active", active);
        if (active) {
            link.setAttribute("aria-current", "page");
            selected = true;
        } else {
            link.removeAttribute("aria-current");
        }
    }
})();
