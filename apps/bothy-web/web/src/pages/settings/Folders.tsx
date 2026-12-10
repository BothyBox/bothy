// Folders - what Bothy Files serves on an installed box, chosen by an admin
// (lib/folders.ts, apps/bothy-common/bothy_common/sources.py).
//
// The picker lists DIRECTORIES ONLY, from the one folder the box mounts, and the
// service leaves out everything that can never be served. Nothing here decides
// what is safe: the reader re-checks every record against its own mounts, so
// "editable" is only offered where the box can actually write.
//
// The whole list is versioned: a change made from a stale page is refused (409)
// and the list is read again.

import { ChevronRight, Folder as FolderIcon, Plus } from 'lucide-react';
import { useCallback, useState } from 'react';
import { SettingBlock } from '../../components/settings/SettingBlock';
import { Loading, Refusal, useLoad } from '../../components/settings/bits';
import { Button } from '../../components/ui/Button';
import { Dialog } from '../../components/ui/Dialog';
import { Icon } from '../../components/ui/Icon';
import {
  browseFolder, fetchFolders, fetchFolderStatus, NAME_PATTERN, removeFolder, saveFolder, suggestName,
  type Folder, type FolderList, type FolderStatus,
} from '../../lib/folders';
import { statusOf } from '../../lib/http';
import { fetchLocks, setLock } from '../../lib/locks';
import './Folders.css';

export function FoldersSettings() {
  return (
    <SettingBlock id="folder-sources" badge="admin">
      <FoldersBody />
    </SettingBlock>
  );
}

const messageOf = (e: unknown) => (statusOf(e) === 409
  ? 'Someone changed the list while you were looking. It has been read again; make your change once more.'
  : e instanceof Error ? e.message : String(e));

/** The base folder and a source's path in it, as one host path. */
const hostPath = (base: string, path: string) => (path ? `${base.replace(/\/$/, '')}/${path}` : base);

function FoldersBody() {
  const list = useLoad((signal) => fetchFolders(signal), []);
  const status = useLoad((signal) => fetchFolderStatus(signal), []);
  const [saved, setSaved] = useState<FolderList | null>(null);
  const [editing, setEditing] = useState<{ was: Folder | null } | null>(null);
  const [arming, setArming] = useState<string | null>(null);
  const [fault, setFault] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const shown = saved ?? list.data;

  const reread = useCallback(() => {
    setSaved(null);
    list.reload();
    status.reload();
  }, [list, status]);

  const done = (next: FolderList) => {
    setSaved(next);
    setEditing(null);
    setArming(null);
    setFault(null);
    status.reload();
  };

  if (list.loading && !shown) return <Loading rows={4} />;
  if (list.error && !shown) {
    const s = statusOf(list.error);
    if (s === 0 || s === 404) {
      return (
        <p className="set-note">
          This box's Files roots are not chosen here: a checkout declares them in{' '}
          <span className="mono">apps/bothy-files/policy.toml</span>. An installed Basecamp box has them in this
          page.
        </p>
      );
    }
    return (
      <>
        <Refusal error={list.error} needs="admin" what="the folders" />
        <Button variant="ghost" size="sm" onClick={list.reload}>Retry</Button>
      </>
    );
  }
  if (!shown) return null;
  const st: FolderStatus | null = status.data;
  const base = st?.base ?? '~';

  const remove = async (name: string) => {
    setBusy(true);
    setFault(null);
    try {
      done(await removeFolder(name, shown.version));
    } catch (e) {
      setFault(messageOf(e));
      if (statusOf(e) === 409) reread();
    } finally {
      setBusy(false);
    }
  };

  return (
    <>
      <p className="set-note">
        Each folder below is a root in Files, for everyone with the <span className="mono">viewer</span> role;
        an editable one can be changed by <span className="mono">editor</span>. Folders are chosen from{' '}
        <span className="mono">{base}</span>
        {st && (st.editArea
          ? <>, and only what lies in <span className="mono">{hostPath(base, st.editArea)}</span> can be editable.</>
          : <>; this box was installed with no editable folder.</>)}{' '}
        Hidden folders at the top of it, credentials, backups and BothyBox's own files are never served. The
        install's own <span className="mono">notes</span> folder is always there.
      </p>
      {shown.locked && <Locked onUnlocked={reread} />}
      {shown.error && <p className="set-fault" role="alert">{shown.error}</p>}
      {fault && <p className="set-fault" role="alert">{fault}</p>}
      {shown.sources.length === 0 ? (
        <p className="set-note">No folder has been added: Files serves the notes only.</p>
      ) : (
        <div className="tbl-wrap scroll-shade set-tbl">
          <table className="tbl as-cards fld-tbl">
            <thead>
              <tr>
                <th scope="col">Name</th><th scope="col">Folder</th><th scope="col">Access</th>
                <th scope="col">Projects</th><th scope="col"><span className="sr-only">Actions</span></th>
              </tr>
            </thead>
            <tbody>
              {shown.sources.map((s) => {
                const eff = st?.sources[s.name];
                const armed = arming === s.name;
                return (
                  <tr key={s.name}>
                    <th scope="row" className="mono">{s.name}</th>
                    <td data-label="Folder" className="set-wrap">
                      <bdi className="mono">{hostPath(base, s.path)}</bdi>
                      {eff && !eff.ok && <span className="set-cell-sub fld-bad">Not served: {eff.note}</span>}
                      {eff?.ok && eff.note && <span className="set-cell-sub">{eff.note}</span>}
                    </td>
                    <td data-label="Access">{(eff?.ok ? eff.write : s.capabilities.write) ? 'Editable' : 'Read-only'}</td>
                    <td data-label="Projects">{s.capabilities.projects ? 'Scanned' : <span className="dim">no</span>}</td>
                    <td className="fld-actions">
                      <Button variant="ghost" size="sm" disabled={shown.locked || busy}
                        aria-label={`Edit ${s.name}`} onClick={() => setEditing({ was: s })}>Edit</Button>
                      <Button variant={armed ? 'danger' : 'ghost'} size="sm" disabled={shown.locked || busy}
                        aria-label={armed ? `Confirm: stop serving ${s.name}` : `Remove ${s.name}`}
                        onClick={() => (armed ? void remove(s.name) : setArming(s.name))}
                        onBlur={() => setArming(null)}>
                        {armed ? 'Confirm remove' : 'Remove'}
                      </Button>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
      <p className="set-note fld-foot">
        <Button size="sm" disabled={shown.locked} onClick={() => setEditing({ was: null })}>
          <Icon icon={Plus} size="sm" /> Add a folder
        </Button>
        <span>A change takes effect on the next request; removing a folder deletes nothing on the disk.</span>
      </p>
      {editing && (
        <FolderDialog
          was={editing.was}
          list={shown}
          onClose={() => setEditing(null)}
          onSaved={done}
          onStale={reread}
        />
      )}
    </>
  );
}

/** The list starts locked, like BothyBox's own configuration (Settings > Locks). */
function Locked({ onUnlocked }: { onUnlocked: () => void }) {
  const [armed, setArmed] = useState(false);
  const [fault, setFault] = useState<string | null>(null);
  const unlock = async () => {
    setFault(null);
    try {
      const row = (await fetchLocks()).find((r) => r.scope === 'files' && r.category === 'folders');
      if (!row) throw new Error('this box has no such lock');
      await setLock(row, false);
      onUnlocked();
    } catch (e) {
      setFault(e instanceof Error ? e.message : String(e));
    }
  };
  return (
    <div className="set-refusal" role="status">
      <p><b>The folder list is locked.</b> Unlock it to add, change or remove a folder; lock it again in
        Settings › Locks.</p>
      <Button variant={armed ? 'danger' : 'ghost'} size="sm" onClick={() => (armed ? void unlock() : setArmed(true))}
        onBlur={() => setArmed(false)}>
        {armed ? 'Confirm unlock' : 'Unlock'}
      </Button>
      {fault && <p className="set-fault" role="alert">{fault}</p>}
    </div>
  );
}

function FolderDialog({ was, list, onClose, onSaved, onStale }: {
  was: Folder | null;
  list: FolderList;
  onClose: () => void;
  onSaved: (next: FolderList) => void;
  onStale: () => void;
}) {
  const taken = list.sources.filter((s) => s.name !== was?.name).map((s) => s.name);
  const [path, setPath] = useState(was?.path ?? '');
  const [name, setName] = useState(was?.name ?? '');
  const [named, setNamed] = useState(was !== null);
  const [write, setWrite] = useState(was?.capabilities.write ?? false);
  const [projects, setProjects] = useState(was?.capabilities.projects ?? false);
  const [busy, setBusy] = useState(false);
  const [fault, setFault] = useState<string | null>(null);
  const here = useLoad((signal) => browseFolder(path, signal), [path]);

  const shownName = named ? name : suggestName(path, taken);
  const nameFault = !NAME_PATTERN.test(shownName) ? 'Lower-case letters, digits, - and _, starting with a letter.'
    : shownName === 'notes' ? 'notes is the install\'s own folder.'
      : taken.includes(shownName) ? 'There is already a folder of this name.' : null;
  const canWrite = here.data?.editable ?? false;
  const area = here.data?.editArea;
  const crumbs = path ? path.split('/') : [];

  const save = async () => {
    setBusy(true);
    setFault(null);
    try {
      onSaved(await saveFolder(
        { name: shownName, path, capabilities: { write: write && canWrite, projects } },
        was?.name ?? null, list.version,
      ));
    } catch (e) {
      setFault(messageOf(e));
      if (statusOf(e) === 409) onStale();
    } finally {
      setBusy(false);
    }
  };

  return (
    <Dialog
      open
      onOpenChange={(open) => { if (!open) onClose(); }}
      title={was ? `Change ${was.name}` : 'Add a folder'}
      description="Open folders to reach the one to serve. The folder shown at the top is the one that is chosen."
      footer={(
        <>
          <Button variant="ghost" onClick={onClose}>Cancel</Button>
          <Button variant="primary" disabled={busy || !!nameFault || !here.data} onClick={() => void save()}>
            {busy ? 'Saving…' : was ? 'Save' : 'Add folder'}
          </Button>
        </>
      )}
    >
      <nav className="fld-crumbs" aria-label="Chosen folder">
        <button type="button" className="cl-link" onClick={() => setPath('')}><bdi className="mono">{here.data?.base ?? '~'}</bdi></button>
        {crumbs.map((c, i) => (
          <span key={crumbs.slice(0, i + 1).join('/')}>
            <Icon icon={ChevronRight} size="sm" />
            <button type="button" className="cl-link" aria-current={i === crumbs.length - 1 ? 'location' : undefined}
              onClick={() => setPath(crumbs.slice(0, i + 1).join('/'))}>
              <bdi className="mono">{c}</bdi>
            </button>
          </span>
        ))}
      </nav>
      <div className="fld-pick" aria-busy={here.loading}>
        {here.error ? <Refusal error={here.error} needs="admin" what="the folders" />
          : !here.data ? <Loading rows={4} />
            : here.data.folders.length === 0 ? <p className="dim">No folder inside this one can be served.</p>
              : (
                <ul>
                  {here.data.folders.map((f) => (
                    <li key={f.path}>
                      <Button variant="ghost" size="sm" className="fld-row" onClick={() => setPath(f.path)}>
                        <Icon icon={FolderIcon} size="sm" />
                        <bdi className="mono">{f.name}</bdi>
                      </Button>
                    </li>
                  ))}
                </ul>
              )}
      </div>
      {here.data?.truncated && <p className="dim">Only the first {here.data.folders.length} folders are listed.</p>}

      <label className="fld-field">
        <span>Name in Files</span>
        <input className="fld-input mono" value={shownName} maxLength={32} spellCheck={false} autoComplete="off"
          aria-invalid={!!nameFault} aria-describedby="fld-name-note"
          onChange={(e) => { setNamed(true); setName(e.target.value); }} />
        <span id="fld-name-note" className={nameFault ? 'fld-bad' : 'dim'}>
          {nameFault ?? 'The root\'s name in Files and in its links.'}
        </span>
      </label>
      <label className="fld-check">
        <input type="checkbox" checked={write && canWrite} disabled={!canWrite} onChange={(e) => setWrite(e.target.checked)} />
        <span>
          Editable by editors
          <span className="dim">
            {canWrite ? 'Every overwrite keeps a copy of what it replaced.'
              : area ? <>Only folders inside <span className="mono">{area}</span> can be edited.</>
                : 'This box was installed with no editable folder.'}
          </span>
        </span>
      </label>
      <label className="fld-check">
        <input type="checkbox" checked={projects} onChange={(e) => setProjects(e.target.checked)} />
        <span>
          Scan for projects
          <span className="dim">Looks for <span className="mono">project.dev.yml</span> files to show on the Overview.</span>
        </span>
      </label>
      {fault && <p className="set-fault" role="alert">{fault}</p>}
    </Dialog>
  );
}
