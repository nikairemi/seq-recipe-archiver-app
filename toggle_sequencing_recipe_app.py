"""
GUI application to toggle the archive/unarchive state of a sequencing recipe.

Authenticates via the UMA sign-in API (email + password) to obtain a JWT,
then uses that token to call the SamplesDbServer seq-recipes API.
"""

import json
import tkinter as tk
from tkinter import ttk, messagebox
import threading
import requests
import urllib3

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

UMA_SIGNIN_URL = "https://uma.app.ultimagen.com/api/auth/signin"


class RecipeNotFoundError(Exception):
    """Raised when no sequencing recipe exists with the given name."""


class AuthenticationError(Exception):
    """Raised when UMA sign-in fails."""


def authenticate(email: str, password: str) -> str:
    """Sign in to UMA and return the bearer token.

    Raises:
        AuthenticationError: If sign-in fails.
    """
    payload = json.dumps({"email": email, "password": password, "headless": True})
    resp = requests.post(
        UMA_SIGNIN_URL,
        headers={"Content-Type": "application/json"},
        data=payload,
        verify=False,
        timeout=30,
    )
    if resp.status_code != 200:
        raise AuthenticationError(
            f"Authentication failed (HTTP {resp.status_code}): {resp.text}"
        )
    token = resp.json().get("token", resp.text.strip())
    if not token:
        raise AuthenticationError("No token returned by UMA.")
    return token


def _build_headers(token: str) -> dict:
    return {
        "Authorization": token,
        "Content-Type": "application/json",
    }


def get_recipe(host: str, jwt: str, name: str) -> dict:
    url = f"{host.rstrip('/')}/api/v2/seq-recipes"
    response = requests.get(
        url, headers=_build_headers(jwt), params={"name": name}, timeout=30, verify=False
    )
    response.raise_for_status()
    recipes = response.json()
    if not recipes:
        raise RecipeNotFoundError(f"No sequencing recipe found with name '{name}'")
    return recipes[0]


def list_recipes(host: str, token: str) -> list[dict]:
    """Return all sequencing recipes from the host (archived and active)."""
    url = f"{host.rstrip('/')}/api/v2/seq-recipes"
    response = requests.get(url, headers=_build_headers(token), timeout=30, verify=False)
    response.raise_for_status()
    return response.json()


def toggle_sequencing_recipe_archive(host: str, jwt: str, name: str) -> bool:
    recipe = get_recipe(host, jwt, name)
    is_archived = recipe.get("isArchived", False)
    url = f"{host.rstrip('/')}/api/v2/seq-recipes"
    response = requests.put(
        url,
        headers=_build_headers(jwt),
        json={**recipe, "isArchived": not is_archived},
        timeout=30,
        verify=False,
    )
    response.raise_for_status()
    return not is_archived


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("Sequencing Recipe Archive Toggle")
        self.resizable(False, False)
        self._token: str | None = None
        self._build_ui()

    # ------------------------------------------------------------------
    # UI construction
    # ------------------------------------------------------------------
    def _build_ui(self):
        # ---- Credentials section ----
        cred_lf = ttk.LabelFrame(self, text=" UMA Credentials ", padding=15)
        cred_lf.grid(row=0, column=0, padx=20, pady=(20, 8), sticky="ew")

        ttk.Label(cred_lf, text="Email:").grid(row=0, column=0, sticky="w", pady=(0, 6))
        self.email_var = tk.StringVar()
        ttk.Entry(cred_lf, textvariable=self.email_var, width=42).grid(
            row=0, column=1, padx=(10, 0), pady=(0, 6)
        )

        ttk.Label(cred_lf, text="Password:").grid(row=1, column=0, sticky="w", pady=(0, 6))
        self.password_var = tk.StringVar()
        self.pw_entry = ttk.Entry(cred_lf, textvariable=self.password_var, width=42, show="*")
        self.pw_entry.grid(row=1, column=1, padx=(10, 0), pady=(0, 6))

        self.show_pw_var = tk.BooleanVar()
        ttk.Checkbutton(
            cred_lf, text="Show", variable=self.show_pw_var,
            command=lambda: self.pw_entry.config(show="" if self.show_pw_var.get() else "*")
        ).grid(row=1, column=2, padx=(6, 0))

        # Auth status + button on same row
        auth_row = ttk.Frame(cred_lf)
        auth_row.grid(row=2, column=0, columnspan=3, pady=(8, 0), sticky="ew")

        self.signin_btn = ttk.Button(auth_row, text="Sign In", command=self._on_signin)
        self.signin_btn.pack(side="left")

        self.auth_status_var = tk.StringVar(value="Not signed in.")
        self.auth_label = ttk.Label(auth_row, textvariable=self.auth_status_var, foreground="gray")
        self.auth_label.pack(side="left", padx=(12, 0))

        # ---- Recipe section ----
        recipe_lf = ttk.LabelFrame(self, text=" Recipe ", padding=15)
        recipe_lf.grid(row=1, column=0, padx=20, pady=(0, 8), sticky="ew")

        ttk.Label(recipe_lf, text="Host URL:").grid(row=0, column=0, sticky="w", pady=(0, 6))
        self.host_var = tk.StringVar(value="https://")
        ttk.Entry(recipe_lf, textvariable=self.host_var, width=50).grid(
            row=0, column=1, padx=(10, 0), pady=(0, 6)
        )

        self.load_btn = ttk.Button(recipe_lf, text="Load Recipes", command=self._on_load_recipes)
        self.load_btn.grid(row=0, column=2, padx=(8, 0), pady=(0, 6))

        # Treeview listing recipes
        cols = ("name", "status")
        self.tree = ttk.Treeview(
            recipe_lf, columns=cols, show="headings", height=8, selectmode="browse"
        )
        self.tree.heading("name", text="Recipe Name")
        self.tree.heading("status", text="Status")
        self.tree.column("name", width=320, anchor="w")
        self.tree.column("status", width=90, anchor="center")
        self.tree.grid(row=1, column=0, columnspan=3, pady=(4, 6), sticky="ew")
        self.tree.bind("<<TreeviewSelect>>", self._on_recipe_select)

        sb = ttk.Scrollbar(recipe_lf, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=sb.set)
        sb.grid(row=1, column=3, pady=(4, 6), sticky="ns")

        ttk.Label(recipe_lf, text="Recipe Name:").grid(row=2, column=0, sticky="w", pady=(4, 0))
        self.name_var = tk.StringVar()
        ttk.Entry(recipe_lf, textvariable=self.name_var, width=50).grid(
            row=2, column=1, columnspan=2, padx=(10, 0), pady=(4, 0), sticky="w"
        )

        # ---- Action buttons ----
        btn_frame = ttk.Frame(self)
        btn_frame.grid(row=2, column=0, pady=(4, 8))

        self.toggle_btn = ttk.Button(btn_frame, text="Toggle Archive", command=self._on_toggle)
        self.toggle_btn.pack(side="left")

        # ---- Status bar ----
        self.status_var = tk.StringVar(value="Ready.")
        ttk.Label(self, textvariable=self.status_var, foreground="gray").grid(
            row=3, column=0, padx=20, pady=(0, 16), sticky="w"
        )

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------
    def _on_recipe_select(self, _event=None):
        selected = self.tree.selection()
        if selected:
            name = self.tree.item(selected[0], "values")[0]
            self.name_var.set(name)

    def _set_busy(self, busy: bool):
        state = "disabled" if busy else "normal"
        for btn in (self.signin_btn, self.load_btn, self.toggle_btn):
            btn.config(state=state)
        if busy:
            self.status_var.set("Working...")

    def _validate_recipe_inputs(self):
        if not self._token:
            messagebox.showwarning("Not Signed In", "Please sign in first.")
            return None
        host = self.host_var.get().strip()
        name = self.name_var.get().strip()
        if not host or not name:
            messagebox.showwarning("Missing Input", "Please fill in Host URL and Recipe Name.")
            return None
        return host, name

    # ------------------------------------------------------------------
    # Load recipes list
    # ------------------------------------------------------------------
    def _on_load_recipes(self):
        if not self._token:
            messagebox.showwarning("Not Signed In", "Please sign in first.")
            return
        host = self.host_var.get().strip()
        if not host:
            messagebox.showwarning("Missing Input", "Please enter a Host URL.")
            return
        self._set_busy(True)

        def task():
            try:
                recipes = list_recipes(host, self._token)
                self.after(0, lambda: self._populate_tree(recipes))
                self.after(0, lambda: self.status_var.set(f"Loaded {len(recipes)} recipes."))
            except requests.RequestException as exc:
                self.after(0, lambda: self.status_var.set(f"Request error: {exc}"))
                self.after(0, lambda: messagebox.showerror("Error", str(exc)))
            finally:
                self.after(0, lambda: self._set_busy(False))

        threading.Thread(target=task, daemon=True).start()

    def _populate_tree(self, recipes: list):
        self.tree.delete(*self.tree.get_children())
        for r in sorted(recipes, key=lambda x: x.get("name", "").lower()):
            name = r.get("name", "")
            status = "Archived" if r.get("isArchived") else "Active"
            tag = "archived" if r.get("isArchived") else "active"
            self.tree.insert("", "end", values=(name, status), tags=(tag,))
        self.tree.tag_configure("archived", foreground="gray")
        self.tree.tag_configure("active", foreground="black")

    # ------------------------------------------------------------------
    # Sign-in
    # ------------------------------------------------------------------
    def _on_signin(self):
        email = self.email_var.get().strip()
        password = self.password_var.get()
        if not email or not password:
            messagebox.showwarning("Missing Input", "Please enter your email and password.")
            return
        self._set_busy(True)
        self.auth_status_var.set("Signing in...")
        self.auth_label.config(foreground="gray")

        def task():
            try:
                token = authenticate(email, password)
                self._token = token
                self.after(0, lambda: self.auth_status_var.set(f"Signed in as {email}"))
                self.after(0, lambda: self.auth_label.config(foreground="green"))
                self.after(0, lambda: self.status_var.set("Authentication successful."))
            except AuthenticationError as exc:
                self._token = None
                self.after(0, lambda: self.auth_status_var.set("Sign-in failed."))
                self.after(0, lambda: self.auth_label.config(foreground="red"))
                self.after(0, lambda: self.status_var.set(str(exc)))
                self.after(0, lambda: messagebox.showerror("Authentication Error", str(exc)))
            except requests.RequestException as exc:
                self._token = None
                self.after(0, lambda: self.auth_status_var.set("Sign-in failed."))
                self.after(0, lambda: self.auth_label.config(foreground="red"))
                self.after(0, lambda: self.status_var.set(f"Request error: {exc}"))
                self.after(0, lambda: messagebox.showerror("Connection Error", str(exc)))
            finally:
                self.after(0, lambda: self._set_busy(False))

        threading.Thread(target=task, daemon=True).start()

    # ------------------------------------------------------------------
    # Toggle archive
    # ------------------------------------------------------------------
    def _on_toggle(self):
        inputs = self._validate_recipe_inputs()
        if not inputs:
            return
        host, name = inputs

        if not messagebox.askyesno("Confirm", f"Toggle archive state for recipe '{name}'?"):
            return

        self._set_busy(True)

        def task():
            try:
                new_archived = toggle_sequencing_recipe_archive(host, self._token, name)
                state = "archived" if new_archived else "unarchived"
                self.after(0, lambda: self.status_var.set(f"Successfully {state} recipe '{name}'."))
                self.after(0, lambda: messagebox.showinfo("Success", f"Recipe '{name}' is now {state}."))
                # Refresh the list so the status column updates immediately
                self.after(0, lambda: self._on_load_recipes())
            except RecipeNotFoundError as exc:
                self.after(0, lambda: self.status_var.set(f"Not found: {exc}"))
                self.after(0, lambda: messagebox.showerror("Error", str(exc)))
            except requests.RequestException as exc:
                self.after(0, lambda: self.status_var.set(f"Request error: {exc}"))
                self.after(0, lambda: messagebox.showerror("Error", str(exc)))
            finally:
                self.after(0, lambda: self._set_busy(False))

        threading.Thread(target=task, daemon=True).start()


if __name__ == "__main__":
    app = App()
    app.mainloop()
