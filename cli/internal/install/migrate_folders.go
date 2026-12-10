package install

import (
	"encoding/json"
	"fmt"
	"os"
	"path/filepath"
	"strings"
)

// The checkout's Files roots, carried as folder sources (Settings > Folders).
// The dev box serves `home` and `projects` read-only and `stacks` (the checkout)
// writable, from apps/bothy-files/policy.toml; the installed box serves what its
// list says, so migrate writes that list. `notes` stays the install's own root.
//
// The list is a SEED: bothy-settings imports it only while the setting has never
// been written, so it never undoes what an admin chose since.

// folderSource is one record of apps/bothy-common/bothy_common/sources.py. The
// reader validates it again: a record it would refuse, refuses the whole file.
type folderSource struct {
	Name         string          `json:"name"`
	Path         string          `json:"path"`
	Capabilities map[string]bool `json:"capabilities"`
}

func newFolderSource(name, path string, write, projects bool) folderSource {
	return folderSource{Name: name, Path: path, Capabilities: map[string]bool{"write": write, "projects": projects}}
}

// sourceRel is dir's path from the base, when it may be a source: the base
// itself, or a folder inside it that is not one the readers never serve.
func sourceRel(dir, base string) (string, bool) {
	if realDir(dir) == realDir(base) {
		return "", true
	}
	rel := editRel(dir, base)
	if rel == "" || len(rel) > 512 || strings.ContainsAny(rel, "\\\n\r\t") {
		return "", false
	}
	for i, part := range strings.Split(rel, "/") {
		switch {
		case i == 0 && (strings.HasPrefix(part, ".") || part == "backups"):
			return "", false
		case part == ".git" || part == ".ssh" || part == ".gnupg" || part == "secrets":
			return "", false
		}
	}
	return rel, true
}

func isDir(p string) bool {
	fi, err := os.Stat(p)
	return err == nil && fi.IsDir()
}

// readFolders decides the two folder inputs and the sources, from what the
// checkout's compose mounts: HOME_ROOT, PROJECTS_ROOT and the checkout itself.
func (m *migration) readFolders() {
	if !m.st.hasModule("folders") {
		return
	}
	o := m.mo.Options
	if m.mo.Inputs == nil {
		m.mo.Inputs = map[string]string{}
	}
	set := func(name, v, from string) {
		if m.mo.Inputs[name] == "" {
			m.mo.Inputs[name], m.inputs[name] = v, from
		}
	}
	set("FILES_DIR", realDir(m.checkoutVar("HOME_ROOT", m.mo.Home)), "the checkout's HOME_ROOT")
	base := m.mo.Inputs["FILES_DIR"]
	if err := CheckInput("base-directory", base); err != nil {
		m.refuse("the folder Files would be chosen from, %s, %v: pass --files-dir", base, err)
		return
	}
	if err := pathNotInsideInstall(base, o.DataDir, o.ConfigDir); err != nil {
		m.refuse("the folder Files would be chosen from, %s, %v: pass --files-dir", base, err)
		return
	}
	projects := realDir(m.checkoutVar("PROJECTS_ROOT", filepath.Join(m.mo.Home, "projects")))
	if isDir(projects) && CheckInput("edit-directory", projects) == nil && checkEditDir(projects, base, o.DataDir, o.ConfigDir) == nil {
		set("FILES_EDIT_DIR", projects, "the checkout's PROJECTS_ROOT")
	}
	edit := m.mo.Inputs["FILES_EDIT_DIR"]

	m.folders = []folderSource{newFolderSource("home", "", false, false)}
	if rel, ok := sourceRel(projects, base); ok && rel != "" && isDir(projects) {
		m.folders = append(m.folders, newFolderSource("projects", rel, false, true))
	} else {
		m.notes = append(m.notes, fmt.Sprintf("Files: no `projects` folder is carried: %s is not an ordinary folder inside %s (add one in Settings > Folders)", projects, base))
	}
	rel, ok := sourceRel(m.mo.From, base)
	if !ok || rel == "" {
		m.notes = append(m.notes, fmt.Sprintf("Files: no `stacks` folder is carried, so no config forms: the checkout %s is not an ordinary folder inside %s", m.mo.From, base))
		return
	}
	write := edit != "" && insidePath(realDir(m.mo.From), realDir(edit))
	if !write {
		where := edit
		if where == "" {
			where = "none"
		}
		m.notes = append(m.notes, fmt.Sprintf("Files: `stacks` will be READ-ONLY (so no config forms): only one folder can be editable (--files-edit-dir, here %s) and the checkout %s is not inside it. Move the checkout under it (leaving a symlink) before migrating, or pass --files-edit-dir", where, m.mo.From))
	}
	m.folders = append(m.folders, newFolderSource("stacks", rel, write, false))
}

// folderSeedPath is where bothy-settings reads the seed (SOURCES_SEED).
func folderSeedPath(o Options) string {
	return filepath.Join(o.stackDir(), "bothy-settings", "share", "seed.json")
}

func writeFolderSeed(o Options, sources []folderSource) error {
	b, err := json.MarshalIndent(map[string]any{"schema": 1, "sources": sources}, "", " ")
	if err != nil {
		return err
	}
	p := folderSeedPath(o)
	if err := os.MkdirAll(filepath.Dir(p), 0o755); err != nil {
		return err
	}
	return atomicWrite(p, append(b, '\n'), 0o600)
}

// printFolders is the dry run's account of what Files will serve.
func (m *migration) printFolders(p func(string, ...any)) {
	if len(m.folders) == 0 {
		return
	}
	base := m.mo.Inputs["FILES_DIR"]
	p("\nFiles folders (Settings > Folders; chosen from %s, mounted read-only):", base)
	for _, s := range m.folders {
		access := "read-only"
		if s.Capabilities["write"] {
			access = "editable"
		}
		extra := ""
		if s.Capabilities["projects"] {
			extra = ", scanned for projects"
		}
		p("  %-10s %s, %s%s", s.Name, filepath.Join(base, s.Path), access, extra)
	}
	p("  %-10s %s", "notes", "the notes folder, as in the live state below")
	if edit := m.mo.Inputs["FILES_EDIT_DIR"]; edit != "" {
		p("  only %s is mounted writable: nothing outside it can be edited from a browser", edit)
	}
}
