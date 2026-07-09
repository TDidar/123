const navLinks = document.querySelectorAll('a[href^="#"]');

navLinks.forEach((link) => {
  link.addEventListener("click", (event) => {
    const targetId = link.getAttribute("href");
    const target = targetId ? document.querySelector(targetId) : null;

    if (!target) {
      return;
    }

    event.preventDefault();
    target.scrollIntoView({ behavior: "smooth", block: "start" });
  });
});

const activityDot = document.querySelector(".dot.active");

if (activityDot) {
  setInterval(() => {
    activityDot.style.opacity = activityDot.style.opacity === "0.45" ? "1" : "0.45";
  }, 900);
}
