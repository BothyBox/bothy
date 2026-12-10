package install

import (
	"bytes"
	"io/fs"
	"os"
	"path"
	"path/filepath"
	"sort"
	"strconv"
	"strings"
)

// What a migrated box would LOSE, by name (#589). The dry run's "not migrated /
// unsupported" list is what the owner reads before the window, so everything
// the checkout does that the installed box will not do is named here with its
// consequence - never left for the owner to supplement from memory.

// closedPortUsers: who on a dev box uses a port that the installed stack does
// not publish, and what replaces it. Ports a module of the set publishes are
// not "closed" and never reach this table.
var closedPortUsers = map[int]string{
	5432: "psql and a database MCP server on this machine (postgresql://...@127.0.0.1:5432); the postgres-port module publishes it on 127.0.0.1 - add it with `bothy module add postgres-port`",
	8428: "VictoriaMetrics' own UI and API (vmui, `just doctor`): on the installed box the portal's queries go through /-/api/prom/* behind the login, and Grafana reads it by name",
	3100: "Loki's API, and the in-cluster Alloy DaemonSet that pushes pod logs to the host's :3100 (k8s/monitoring/alloy.yaml): its pushes fail; the cluster module's Alloy reads pod logs through the API server instead (k8s/monitoring/pod-logs-rbac.yaml)",
	9100: "node-exporter's page: on the installed box /-/api/node/metrics",
	8082: "cAdvisor's UI: it holds the host, so an installed box never publishes it; its numbers are in VictoriaMetrics and Grafana",
	8100: "the Files sandbox origin (raw file bytes, archives): an installed box routes neither",
}

// envKeyConsequence: what stops when a checkout .env key is left behind.
func envKeyConsequence(k string) string {
	switch {
	case strings.HasPrefix(k, "GF_"):
		return "a Grafana setting the installed Grafana does not take: whatever it changed is back to Grafana's default"
	case k == "BOTHY_BACKUP_MIRROR":
		return "the backups' second copy on another device stops unless the installed backup is given it (#588)"
	case k == "OCI_NODE":
		return "the OCI data sources' node: with no monitoring/oci-auth.env there is nothing to carry it for"
	}
	return ""
}

// losses is the list the dry run prints under "not migrated / unsupported".
func (m *migration) losses() []string {
	var out []string
	// Settings > Users & roles, Credentials, Backups, Audit (settings-admin)
	if m.st.hasModule("settings-admin") {
		out = append(out, "Settings > Users & roles, Credentials, Backups and Audit: carried (settings-admin), behind the operator role as on the dev box. The Keycloak client bothy-admin keeps its secret (keycloak-init reads it from the adopted realm; the checkout's file is not copied). Credentials and Backups need the host layer's inventory timer (core: any --host)")
	} else if m.st.hasModule("ops") {
		out = append(out, "Settings > Users & roles, Credentials, Backups and Audit: LOST - this set has no settings-admin module, so /-/api/admin/* answers the portal page")
	}
	// Grafana's OCI data sources
	switch {
	case m.ociFile != "":
		out = append(out, "Grafana's OCI data sources (OCI Prometheus, OCI Loki, OCI Tempo): carried (oci-sources) - the node from .env's OCI_NODE, the token and CA imported from "+m.ociFile+" (never printed)")
	case m.ociSkip != "":
		out = append(out, "Grafana's OCI data sources (OCI Prometheus, OCI Loki, OCI Tempo): NOT carried - "+m.ociSkip)
	}
	// closed ports, by what used them
	var closed []string
	inst := m.installedPorts()
	for _, r := range m.ports {
		if _, ok := inst[r.Port]; !ok {
			closed = append(closed, strconv.Itoa(r.Port))
		}
	}
	if len(closed) > 0 {
		out = append(out, "ports "+strings.Join(closed, ", ")+" close: anything on this machine that used them loses them (each closed row under ports says who)")
	}
	// .env keys left behind, by consequence
	var keys []string
	for _, k := range m.otherKeys {
		if k == "BOTHY_BACKUP_MIRROR" && m.mirror != "" {
			continue // carried into the host layer's host.env (--host), as "the host layer" section says
		}
		if c := envKeyConsequence(k); c != "" {
			keys = append(keys, k+": "+c)
		}
	}
	sort.Strings(keys)
	for _, k := range keys {
		out = append(out, ".env "+k)
	}
	return out
}

// ociAuthFile is the checkout's oci-auth.env (scripts/gen-oci-grafana-token.sh
// writes it under BOTHY_MONITORING_SECRETS), when it exists.
func (m *migration) ociAuthFile() string {
	dir := m.checkoutVar("BOTHY_MONITORING_SECRETS", "")
	if dir == "" || !filepath.IsAbs(dir) {
		dir = filepath.Join(m.mo.From, "monitoring")
	}
	f := filepath.Join(dir, "oci-auth.env")
	if fi, err := os.Stat(f); err == nil && fi.Mode().IsRegular() {
		return f
	}
	return ""
}

// readOCI carries Grafana's OCI data sources (#596): with an oci-auth.env and
// .env's OCI_NODE, the migrate adds oci-sources and imports the token and CA
// from that file, exactly as it imports .env. Only the two declared names are
// taken (its OCI_K8S_SERVER is rebuilt from OCI_NODE); values are checked
// here, before anything stops, and never printed.
func (m *migration) readOCI() {
	f := m.ociAuthFile()
	if f == "" || m.env == nil {
		return
	}
	b, err := os.ReadFile(f)
	if err != nil {
		m.ociSkip = f + " does not read (" + err.Error() + ")"
		return
	}
	kv, err := ParseEnvFile(b)
	switch {
	case err != nil:
		m.ociSkip = f + ": " + err.Error()
		return
	case m.env["OCI_NODE"] == "":
		m.ociSkip = ".env has no OCI_NODE; after the migrate: `bothy module add oci-sources --oci-node ADDR --import-env " + f + "`"
		return
	case CheckInput("address", m.env["OCI_NODE"]) != nil:
		m.ociSkip = ".env's OCI_NODE is not an address"
		return
	}
	for _, k := range []struct{ name, kind string }{{"OCI_K8S_TOKEN", "token"}, {"OCI_K8S_CA", "pem"}} {
		if err := checkKind(k.kind, kv[k.name]); err != nil || kv[k.name] == "" {
			m.ociSkip = f + "'s " + k.name + " is missing or malformed"
			return
		}
		if v := m.env[k.name]; v != "" && v != kv[k.name] {
			m.ociSkip = ".env and " + f + " disagree on " + k.name
			return
		}
	}
	for _, k := range []string{"OCI_K8S_TOKEN", "OCI_K8S_CA"} {
		m.env[k] = kv[k] // compared by sha256 after the install, like .env's
	}
	m.ociFile = f
	m.addModules = append(m.addModules, "oci-sources")
}

func (m *migration) importExtra() []string {
	if m.ociFile == "" {
		return nil
	}
	return []string{m.ociFile}
}

// grafana is the dry run's Grafana section: every item of the checkout's
// Grafana, and how the installed one gets it (carried by the release, by an
// input or a secret from .env, or in the adopted database).
func (m *migration) grafana() []string {
	if !m.st.hasModule("dashboards") {
		return nil
	}
	diff := m.grafanaFileDiffs()
	from := func(dir string) string {
		var d []string
		for _, f := range diff {
			if strings.HasPrefix(f, dir) {
				d = append(d, f)
			}
		}
		if len(d) == 0 {
			return "carried: the release's files"
		}
		return "PARTLY: the release's files are installed; NOT carried from the checkout: " + strings.Join(d, ", ")
	}
	out := []string{
		"database           carried: the adopted volume monitoring_grafana_data - hand-made dashboards and folders, users and passwords, service accounts and their tokens, preferences, silences, annotations, anything made in the UI, installed plugins",
		"data sources       carried: Prometheus and Loki from the release, under the same uids (no login: VictoriaMetrics is not published); the OCI ones as said under \"not migrated / unsupported\"",
		"dashboards         " + from("monitoring/dashboards/") + " (box-health stays the home page)",
		"alert rules        " + from("monitoring/provisioning/alerting/") + " (rules, the e-mail contact point, the notification policy)",
	}
	switch {
	case m.env["GF_SMTP_ENABLED"] != "true":
		out = append(out, "alert e-mail       none to carry: GF_SMTP_ENABLED is not true in .env, so no mail is sent today either")
	default:
		pw := "GF_SMTP_PASSWORD imported as a secret"
		if m.env["GF_SMTP_PASSWORD"] == "" {
			pw = "no GF_SMTP_PASSWORD in .env"
		}
		var set []string
		for _, in := range m.st.Meta.Inputs {
			if (strings.HasPrefix(in.Name, "GF_SMTP_") || in.Name == "ALERT_EMAIL_TO") && m.inputs[in.Name] != "" {
				set = append(set, in.Name)
			}
		}
		out = append(out, "alert e-mail       carried: "+strings.Join(set, ", ")+"; "+pw)
		if m.env["ALERT_EMAIL_TO"] == "" && m.mo.Inputs["ALERT_EMAIL_TO"] == "" {
			out = append(out, "                   (ALERT_EMAIL_TO is not set: mail goes to GRAFANA_ADMIN_EMAIL, as today)")
		}
	}
	out = append(out, "admin account      carried: in the database (GRAFANA_PASSWORD imported; GRAFANA_USER and GRAFANA_ADMIN_EMAIL as inputs)")
	if m.st.hasModule("host-metrics") {
		out = append(out, "disk/update data   carried (host-metrics): a second, unrouted node-exporter reads the host filesystem and the updater's textfile; the update metrics need the updater units (--host)")
	}
	out = append(out, "Traefik dashboard  NOT carried: the installed edge exports no metrics, so \"Traefik - edge\" is empty after the migrate")
	return out
}

// grafanaFileDiffs names the checkout's Grafana files that are not what the
// release installs: a local edit or an added file. The data source file is
// different by design (no VictoriaMetrics login) and is not compared; any other
// file beside it is.
func (m *migration) grafanaFileDiffs() []string {
	var out []string
	for _, d := range [][2]string{{"monitoring/dashboards", "grafana/dashboards"}, {"monitoring/provisioning", "grafana/provisioning"}} {
		root := filepath.Join(m.mo.From, filepath.FromSlash(d[0]))
		_ = filepath.WalkDir(root, func(p string, e fs.DirEntry, err error) error {
			if err != nil || !e.Type().IsRegular() || e.Name() == ".gitkeep" {
				return nil
			}
			rel, err := filepath.Rel(root, p)
			if err != nil {
				return nil
			}
			rel = filepath.ToSlash(rel)
			if d[0] == "monitoring/provisioning" && rel == "datasources/datasources.yml" {
				return nil
			}
			have, err := os.ReadFile(p)
			if err != nil || !bytes.Equal(have, m.st.Files[path.Join(d[1], rel)]) {
				out = append(out, path.Join(d[0], rel))
			}
			return nil
		})
	}
	return out
}
