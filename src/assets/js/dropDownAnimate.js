const drop_down = document.querySelector("#user-dropdown");
const drop_down_menu = document.querySelector("#user-dropdown-menu");

function toggleAnimation () {
    drop_down_menu.classList.toggle("show");
    drop_down_menu.classList.toggle("slideIn");
}

drop_down.addEventListener("mouseover", toggleAnimation);
drop_down.addEventListener("mouseout", toggleAnimation);