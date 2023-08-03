const drop_down = document.querySelector("#user-dropdown");
const drop_down_menu = document.querySelector("#user-dropdown-menu");

function slideInAni() {
    drop_down_menu.classList.add("show", "slideIn");
    drop_down_menu.classList.remove("slideOut");
}

function slideOutAni() {
    drop_down_menu.classList.remove("slideIn");
    drop_down_menu.classList.add("slideOut");
}

drop_down.addEventListener("mouseover", slideInAni);
drop_down.addEventListener("mouseout", slideOutAni);