const drop_down = document.querySelector("#user-dropdown");
const drop_down_menu = document.querySelector("#user-dropdown-menu");

function slide_in() {
    drop_down_menu.classList.add("show", "slideIn");
    drop_down_menu.classList.remove("slideOut");
}

function slide_out() {
    drop_down_menu.classList.remove("slideIn");
    drop_down_menu.classList.add("slideOut");
}

drop_down.addEventListener("mouseover", slide_in);
drop_down.addEventListener("mouseout", slide_out);