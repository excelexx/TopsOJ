// Get all elements with the class "dropdown"
const dropdowns = document.querySelectorAll(".dropdown");

// Function to slide in the dropdown menu
function slideIn(event) {
  const dropdownMenu = event.currentTarget.querySelector(".dropdown-menu");
  dropdownMenu.style.pointerEvents = "auto";
  dropdownMenu.classList.add("show", "slideIn");
  dropdownMenu.classList.remove("slideOut");
}

// Function to slide out the dropdown menu
function slideOut(event) {
  const dropdownMenu = event.currentTarget.querySelector(".dropdown-menu");
  dropdownMenu.style.pointerEvents = "none";
  dropdownMenu.classList.remove("slideIn");
  dropdownMenu.classList.add("slideOut");
}

// Add event listeners to all dropdowns
dropdowns.forEach((dropdown) => {
  dropdown.addEventListener("mouseover", slideIn);
  dropdown.addEventListener("mouseout", slideOut);
});
