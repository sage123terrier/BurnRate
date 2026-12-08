document.getElementById("login").addEventListener("submit", async (e) => {
  e.preventDefault();
  const err = document.getElementById("error");
  err.classList.add("hidden");
  const res = await fetch("/api/login", {
    method: "POST",
    headers: { "Content-Type": "application/json", "X-Requested-With": "budget-app" },
    body: JSON.stringify({ password: document.getElementById("password").value }),
  });
  if (res.ok) {
    location.href = "/";
  } else {
    const body = await res.json().catch(() => ({}));
    err.textContent = body.detail || "Login failed";
    err.classList.remove("hidden");
  }
});
