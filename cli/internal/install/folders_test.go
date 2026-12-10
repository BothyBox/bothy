package install

import (
	"os"
	"path/filepath"
	"strings"
	"testing"
)

// The two folder inputs (Settings > Folders): the base is mounted read-only and
// may hold the install; the edit folder is mounted writable and must be
// narrower than the base, ordinary, and nowhere near the install.

func folderTree(t *testing.T) (home string, o Options) {
	t.Helper()
	home = realDir(t.TempDir())
	for _, d := range []string{"projects/app", ".ssh", ".config/bothy", "backups", "projects/x/secrets", "inst", "work"} {
		if err := os.MkdirAll(filepath.Join(home, d), 0o755); err != nil {
			t.Fatal(err)
		}
	}
	return home, Options{DataDir: filepath.Join(home, "inst"), ConfigDir: filepath.Join(home, ".config", "bothy")}
}

func TestEditFolderIsNarrowOrdinaryAndOutsideTheInstall(t *testing.T) {
	home, o := folderTree(t)
	ok := func(p string) error { return checkEditDir(p, home, o.DataDir, o.ConfigDir) }
	if err := ok(filepath.Join(home, "projects")); err != nil {
		t.Errorf("projects refused: %v", err)
	}
	link := filepath.Join(home, "to-ssh")
	if err := os.Symlink(".ssh", link); err != nil {
		t.Fatal(err)
	}
	for _, p := range []string{"", ".", ".ssh", ".config", "backups", "projects/x/secrets", "inst", "to-ssh"} {
		if err := ok(filepath.Join(home, p)); err == nil {
			t.Errorf("%q may not be writable", p)
		}
	}
	if err := ok(filepath.Dir(home)); err == nil {
		t.Error("a folder above the base may not be writable")
	}
}

func TestBaseFolderMayHoldTheInstallNotLieInIt(t *testing.T) {
	home, o := folderTree(t)
	if err := pathNotInsideInstall(home, o.DataDir, o.ConfigDir); err != nil {
		t.Errorf("the home refused: %v", err)
	}
	for _, p := range []string{o.DataDir, o.ConfigDir} {
		if pathNotInsideInstall(p, o.DataDir, o.ConfigDir) == nil {
			t.Errorf("%s accepted as the base", p)
		}
	}
}

func TestFolderDefaultsAndWhatTheReaderIsTold(t *testing.T) {
	home, o := folderTree(t)
	t.Setenv("HOME", home)
	set, err := LoadStackSet("full", nil)
	if err != nil {
		t.Fatal(err)
	}
	o.Inputs = map[string]string{"BOX_IP": "192.0.2.10", "DEV_LOGIN_USER": "a@example.test"}
	got, err := resolveInputs(o, set, nil)
	if err != nil {
		t.Fatal(err)
	}
	if got["FILES_DIR"] != home || got["FILES_EDIT_DIR"] != filepath.Join(home, "projects") {
		t.Fatalf("defaults: %q %q", got["FILES_DIR"], got["FILES_EDIT_DIR"])
	}
	o.Inputs = got
	env := folderEnv(set, o)
	for _, want := range []string{"BOTHY_FILES_EDIT_REL=projects\n", "BOTHY_FILES_FORBID=base/inst:base/.config/bothy\n"} {
		if !strings.Contains(env, want) {
			t.Errorf("env lacks %q:\n%s", want, env)
		}
	}
	// a box that already has a base and no edit folder keeps none: a folder that
	// appears later never widens what can be written
	rec := &Receipt{Inputs: map[string]string{"FILES_DIR": home, "BOX_IP": "192.0.2.10", "DEV_LOGIN_USER": "a@example.test"}}
	o.Inputs = nil
	if got, err = resolveInputs(o, set, rec); err != nil || got["FILES_EDIT_DIR"] != "" {
		t.Errorf("an update defaulted the edit folder: %q %v", got["FILES_EDIT_DIR"], err)
	}
	// a flag naming the base itself, or something outside it, is refused
	for _, bad := range []string{home, filepath.Dir(home), filepath.Join(home, ".ssh")} {
		o.Inputs = map[string]string{"BOX_IP": "192.0.2.10", "DEV_LOGIN_USER": "a@example.test", "FILES_EDIT_DIR": bad}
		if _, err := resolveInputs(o, set, nil); err == nil {
			t.Errorf("--files-edit-dir %s accepted", bad)
		}
	}
}

func TestMigrateSeedsTheCheckoutsRoots(t *testing.T) {
	set, err := LoadStackSet("full", nil)
	if err != nil {
		t.Fatal(err)
	}
	for _, c := range []struct {
		name, checkout string
		write          bool
	}{
		{"inside projects", "projects/BothyBox/bothy", true},
		{"outside projects", "stacks", false},
	} {
		home, o := folderTree(t)
		from := filepath.Join(home, c.checkout)
		if err := os.MkdirAll(from, 0o755); err != nil {
			t.Fatal(err)
		}
		m := &migration{mo: MigrateOptions{Options: o, From: from, Home: home}, st: set,
			getenv: func(string) string { return "" }, inputs: map[string]string{}}
		m.readFolders()
		if len(m.refusals) > 0 {
			t.Fatalf("%s: %v", c.name, m.refusals)
		}
		var got []string
		for _, s := range m.folders {
			got = append(got, s.Name+" "+s.Path+map[bool]string{true: " rw"}[s.Capabilities["write"]]+map[bool]string{true: " projects"}[s.Capabilities["projects"]])
		}
		want := "home |projects projects projects|stacks " + c.checkout + map[bool]string{true: " rw"}[c.write]
		if strings.Join(got, "|") != want {
			t.Errorf("%s: sources %q, want %q", c.name, strings.Join(got, "|"), want)
		}
		if m.mo.Inputs["FILES_DIR"] != home || m.mo.Inputs["FILES_EDIT_DIR"] != filepath.Join(home, "projects") {
			t.Errorf("%s: inputs %v", c.name, m.mo.Inputs)
		}
		if warned := strings.Contains(strings.Join(m.notes, "\n"), "READ-ONLY"); warned == c.write {
			t.Errorf("%s: read-only warning %v", c.name, warned)
		}
		if err := writeFolderSeed(m.mo.Options, m.folders); err != nil {
			t.Fatal(err)
		}
		if _, err := os.Stat(folderSeedPath(m.mo.Options)); err != nil {
			t.Error(err)
		}
	}
}

// The cutover moves the checkout to ~/projects/<org>/<repo> and leaves ~/stacks
// as a symlink: containers started before still carry the old path in their
// compose labels, and unit files name it.
func TestMigrateFindsACheckoutBehindASymlink(t *testing.T) {
	for _, from := range []string{"the link", "the folder"} {
		b := newMigBox(t)
		moved := filepath.Join(b.home, "projects", "BothyBox", "bothy")
		if err := os.MkdirAll(filepath.Dir(moved), 0o755); err != nil {
			t.Fatal(err)
		}
		if err := os.Rename(b.from, moved); err != nil {
			t.Fatal(err)
		}
		if err := os.Symlink(moved, b.from); err != nil {
			t.Fatal(err)
		}
		given := b.from
		if from == "the folder" {
			given = moved
		}
		out, err := b.migrate(func(mo *MigrateOptions) { mo.DryRun, mo.From = true, given })
		if err != nil {
			t.Fatalf("--from %s: %v\n%s", from, err, out)
		}
		for _, want := range []string{"projects/BothyBox/bothy, editable", "stacks-backup.timer", "bothy-collector.timer"} {
			if !strings.Contains(out, want) {
				t.Errorf("--from %s: the dry run does not say %q\n%s", from, want, out)
			}
		}
		if out, err := b.migrate(func(mo *MigrateOptions) { mo.From = given }); err != nil {
			t.Fatalf("--from %s: %v\n%s", from, err, out)
		}
		if out, err := b.migrate(func(mo *MigrateOptions) { mo.Back, mo.From = true, given }); err != nil {
			t.Fatalf("--back --from %s: %v\n%s", from, err, out)
		}
	}
}
