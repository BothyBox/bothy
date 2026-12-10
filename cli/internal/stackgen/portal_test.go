package stackgen

import (
	"io/fs"
	"os"
	"regexp"
	"sort"
	"strings"
	"testing"
	"testing/fstest"

	"gopkg.in/yaml.v3"
)

// overlayFS is the real repo with some files replaced.
type overlayFS struct {
	base  fs.FS
	files fstest.MapFS
}

func (o overlayFS) Open(n string) (fs.File, error) {
	if _, ok := o.files[n]; ok {
		return o.files.Open(n)
	}
	return o.base.Open(n)
}

func realFull(t *testing.T, edit func(name, body string) string, names ...string) (*SetOut, error) {
	t.Helper()
	o := overlayFS{base: os.DirFS(repoRoot), files: fstest.MapFS{}}
	for _, n := range names {
		b, err := fs.ReadFile(o.base, n)
		if err != nil {
			t.Fatal(err)
		}
		got := edit(n, string(b))
		if got == string(b) {
			t.Fatalf("%s: the edit changed nothing", n)
		}
		o.files[n] = &fstest.MapFile{Data: []byte(got)}
	}
	ms, err := Load(o)
	if err != nil {
		return nil, err
	}
	def, err := ms.DefaultSet("full")
	if err != nil {
		return nil, err
	}
	return GenSet(o, ms, "full", def)
}

func routerPaths(t *testing.T, body []byte, name string) []string {
	t.Helper()
	var doc struct {
		HTTP struct {
			Routers     map[string]struct{ Rule string }
			Middlewares map[string]any
		}
	}
	if err := yaml.Unmarshal(body, &doc); err != nil {
		t.Fatal(err)
	}
	var out []string
	for _, m := range pathInRule.FindAllStringSubmatch(doc.HTTP.Routers[name].Rule, -1) {
		out = append(out, m[1])
	}
	sort.Strings(out)
	return out
}

// #616: the portal's discovery reads are the dev box's, path for path and
// rewrite for rewrite, so the two cannot drift apart silently.
func TestPortalAPIMatchesTheDevBox(t *testing.T) {
	dev, err := os.ReadFile(repoRoot + "/edge/dynamic/bothy-api.yml")
	if err != nil {
		t.Fatal(err)
	}
	inst, err := os.ReadFile(repoRoot + "/stack/installed/traefik/portal-api.yml")
	if err != nil {
		t.Fatal(err)
	}
	var d, i struct {
		HTTP struct{ Middlewares map[string]any }
	}
	if err := yaml.Unmarshal(dev, &d); err != nil {
		t.Fatal(err)
	}
	if err := yaml.Unmarshal(inst, &i); err != nil {
		t.Fatal(err)
	}
	for _, r := range []string{"bothy-api-docker", "bothy-api-traefik"} {
		want, got := routerPaths(t, dev, r), routerPaths(t, inst, r)
		if len(want) == 0 || strings.Join(want, " ") != strings.Join(got, " ") {
			t.Errorf("%s routes %v, the dev box %v", r, got, want)
		}
		mw := r + "-rewrite"
		a, _ := yaml.Marshal(d.HTTP.Middlewares[mw])
		b, _ := yaml.Marshal(i.HTTP.Middlewares[mw])
		if string(a) != string(b) {
			t.Errorf("%s differs from the dev box's:\n%s\n%s", mw, b, a)
		}
	}
	// the portal's proxy grants exactly what the dev box's read proxy grants
	env := func(file, svc string) string {
		b, err := os.ReadFile(repoRoot + "/" + file)
		if err != nil {
			t.Fatal(err)
		}
		var c struct {
			Services map[string]struct {
				Image       string
				Environment map[string]string
			}
		}
		if err := yaml.Unmarshal(b, &c); err != nil {
			t.Fatal(err)
		}
		out, _ := yaml.Marshal(c.Services[svc])
		return string(out)
	}
	if a, b := env("apps/bothy/compose.socket-proxy.yml", "socket-read"), env("stack/installed/portal-api/compose.yml", "socket-portal"); a != b {
		t.Errorf("socket-portal's image or grants differ from socket-read's:\n%s\n%s", b, a)
	}
}

// What may be routed to the Traefik API and to the one routed socket proxy.
func TestDiscoveryReadsAreHeld(t *testing.T) {
	const routes, modes, compose = "stack/installed/traefik/portal-api.yml", "stack/modes.yml", "stack/installed/portal-api/compose.yml"
	sub := func(file, old, new string) func(string, string) string {
		return func(n, b string) string {
			if n != file {
				return b
			}
			return strings.Replace(b, old, new, 1)
		}
	}
	re := func(file, pattern, new string) func(string, string) string {
		return func(_, b string) string { return regexp.MustCompile(pattern).ReplaceAllLiteralString(b, new) }
	}
	for _, c := range []struct {
		name, file string
		edit       func(string, string) string
		want       string
	}{
		{"rawdata", routes, sub(routes, "/-/api/traefik/version", "/-/api/traefik/rawdata"), "/api/rawdata, which is not one of its reviewed reads"},
		{"a container's inspect", routes, sub(routes, "/-/api/docker/system/df", "/-/api/docker/containers/x/json"), "/containers/x/json, which is not one of its reviewed reads"},
		{"a rewrite elsewhere", routes, sub(routes, `replacement: "/api/$1"`, `replacement: "/api/rawdata"`), "not one of its reviewed reads"},
		{"any method", routes, re(routes, "Path\\(`/-/api/traefik/overview`\\) && Method\\(`GET`\\)", "Path(`/-/api/traefik/overview`)"), "Method(`GET`)"},
		{"no login", routes, sub(routes, "[bothy-api-docker-rewrite, sso-viewer, sso-errors]", "[bothy-api-docker-rewrite]"), "behind the login"},
		{"API without login", routes, sub(routes, "[bothy-api-traefik-rewrite, sso-viewer, sso-errors]", "[bothy-api-traefik-rewrite]"), "behind the login"},
		{"a prefix", routes, sub(routes, "rule: \"Path(`/-/api/docker/containers/json`)", "rule: \"PathPrefix(`/-/api/docker/`)"), "not an exact Path()"},
		{"a proxy that can write", compose, sub(compose, "POST:           0", "POST:           1"), "POST must be 0"},
		{"a wider proxy", compose, sub(compose, "IMAGES:         0", "IMAGES:         1"), "only CONTAINERS and SYSTEM"},
		{"on devnet too", compose, func(_, b string) string {
			return strings.Replace(strings.Replace(b, "networks: [socketnet]", "networks: [socketnet, devnet]", 1), "\nnetworks:\n", "\nnetworks:\n  devnet:\n    external: true\n", 1)
		}, "only the edge may reach it"},
		{"host access without edge_read", modes, sub(modes, "        edge_read: true\n", ""), "never reachable from outside"},
		{"a scraper entrypoint that is not the metrics one", modes, sub(modes, "edge_scrape: [metrics]", "edge_scrape: [web]"), "only the Prometheus metrics entrypoint"},
	} {
		t.Run(c.name, func(t *testing.T) {
			_, err := realFull(t, c.edit, c.file)
			if err == nil || !strings.Contains(err.Error(), c.want) {
				t.Fatalf("want an error with %q, got %v", c.want, err)
			}
		})
	}
}

// #617 and #618 on the real repo: the edge's metrics are scraped without a
// published port, and the host log folder reaches Alloy read-only.
func TestEdgeMetricsAndHostLogs(t *testing.T) {
	ms, err := Load(os.DirFS(repoRoot))
	if err != nil {
		t.Fatal(err)
	}
	for _, mode := range []string{"mini", "standard", "full"} {
		def, err := ms.DefaultSet(mode)
		if err != nil {
			t.Fatal(err)
		}
		set, err := GenSet(os.DirFS(repoRoot), ms, mode, def)
		if err != nil {
			t.Fatal(err)
		}
		c := string(set.Compose)
		if strings.Contains(c, "dev.portal.project") {
			t.Errorf("%s: a repo project's name would name the whole installed project", mode)
		}
		metrics := containsStr(def, "metrics")
		if got := strings.Contains(c, "- --entrypoints.metrics.address=:8899\n"); got != metrics {
			t.Errorf("%s: the edge's metrics entrypoint open = %v, want %v", mode, got, metrics)
		}
		if got := set.Files["victoriametrics/config/scrape.d/traefik.yml"] != nil; got != metrics {
			t.Errorf("%s: traefik scrape job = %v, want %v", mode, got, metrics)
		}
		for _, p := range set.Meta.Publish {
			if p.Container == 8899 {
				t.Errorf("%s publishes the metrics port", mode)
			}
		}
		if got := strings.Contains(c, "${HOST_LOGS_DIR:-./alloy/host-logs}:/host-logs:ro"); got != containsStr(def, "logs") {
			t.Errorf("%s: host log mount = %v", mode, got)
		}
	}
}
