// Adding images: from the Windows file window, or dropped into the page (IMP-1).
import { useRef, useState } from 'react';
import { api, type ImportResult } from './api';
import { imageName } from './jobs';
import { Pages } from './pages';
import { useApp } from './state';
import { many, t } from './language';

export interface Dropped { path: string; file: File }

/** Every file in what was dropped, with its folders. */
export async function droppedFiles(data: DataTransfer): Promise<Dropped[]> {
  const found: Dropped[] = [];
  const walk = async (entry: FileSystemEntry): Promise<void> => {
    if (entry.isFile) {
      const file = await new Promise<File>((yes, no) => (entry as FileSystemFileEntry).file(yes, no));
      found.push({ path: entry.fullPath.replace(/^\//, ''), file });
      return;
    }
    const reader = (entry as FileSystemDirectoryEntry).createReader();
    for (;;) { // it answers with at most 100 at a time
      const part = await new Promise<FileSystemEntry[]>((yes, no) => reader.readEntries(yes, no));
      if (!part.length) return;
      for (const e of part) await walk(e);
    }
  };
  const files = [...data.files]; // both are only readable before the first wait
  const entries = [...data.items].map((item) => item.webkitGetAsEntry()).filter((entry) => entry !== null);
  for (const entry of entries) await walk(entry);
  return entries.length ? found : files.map((file) => ({ path: file.name, file }));
}

export function AddDialog({ dropped, close }: { dropped: Dropped[] | null; close: () => void }) {
  const app = useApp();
  const [busy, setBusy] = useState('');
  const [answers, setAnswers] = useState<ImportResult[] | null>(null);
  const begun = useRef(false);
  /** The job that is open in Review takes what is added there. */
  const job = app.screen === 'review' ? app.groups.find((g) => g.id === app.jobId) : undefined;

  const run = async (step: () => Promise<ImportResult[] | null>) => {
    await app.attempt(async () => {
      const result = await step();
      if (result) {
        setAnswers(result);
        const added = result.filter((a) => a.image && !a.already_added).map((a) => a.image!.id);
        app.tick(added, true);
        if (job && added.length) await api.moveImages(added, { id: job.id });
      }
    });
    setBusy('');
  };
  const choose = (kind: 'files' | 'folder') => run(async () => {
    setBusy(t`Choose in the window that opened. It may be behind this one.`);
    const paths = await api.choose(kind);
    if (!paths.length) return null;
    setBusy(app.copy || app.status?.catalog_folder ? t`Checking and copying. Large images take a minute.` : t`Checking the images.`);
    return api.addImages(paths, app.copy);
  });
  if (dropped && !begun.current) {
    begun.current = true;
    void run(async () => {
      const total = dropped.reduce((sum, d) => sum + d.file.size, 0) || 1;
      const batch = await api.beginDrop();
      let done = 0;
      for (const { path, file } of dropped) {
        setBusy(t`Copying into the library, ${Math.floor((done / total) * 100)}%`);
        await api.dropFile(batch, path, file);
        done += file.size;
      }
      setBusy(t`Checking the images.`);
      return api.endDrop(batch);
    });
  }

  const added = answers?.filter((a) => a.image && !a.already_added) ?? [];
  if (answers) {
    const last = added.at(-1)?.image ?? answers.find((a) => a.image)?.image;
    return (
      <div className="ask">
        <h2>{added.length ? t`${many(added.length, 'image')} added` : t`No new images`}</h2>
        <div className="answers">
          <Pages items={answers} height={3.7} empty="">
            {(a, i) => (
              <div className="item" key={i}>
                <span aria-hidden="true">{a.problem ? '!' : a.already_added ? '=' : '✓'}</span>
                <div><div className="cut">{a.image ? imageName(a.image) : a.path.split(/[\\/]/).at(-1)}</div>
                  <span className="soft two-lines" title={a.problem ?? a.path}>{a.problem ?? (a.already_added ? t`Already in the library` : a.image!.name)}</span></div>
              </div>
            )}
          </Pages>
        </div>
        <div className="row">
          <button onClick={() => setAnswers(null)}>{t`Add more`}</button>
          <span className="push" />
          <button onClick={close}>{t`Close`}</button>
          {last && <button className="main" onClick={() => { app.show(last.id); close(); }}>{t`Show on the map`}</button>}
        </div>
      </div>
    );
  }
  return (
    <div className="ask">
      <h2>{t`Add images`}</h2>
      <p>{t`Sentinel-1 GRD and Sentinel-2 Level-1C as a .SAFE folder or .zip, Landsat 8 and 9 Level-1 as a folder or .tar. A folder that holds several of them works too.`}</p>
      {job && <p>{t`They go into the job ${job.name}.`}</p>}
      <div className="drop">
        {busy ? <p role="status">{busy}</p> : <p>{t`Drop them anywhere in this window, or`}</p>}
        <div className="row wrap centre">
          <button className="main" disabled={!!busy} onClick={() => choose('files')}>{t`Choose files`}</button>
          <button className="main" disabled={!!busy} onClick={() => choose('folder')}>{t`Choose a folder`}</button>
        </div>
      </div>
      {app.status?.catalog_folder ? <p className="soft">{t`Images are copied into your catalog folder, ${app.status.catalog_folder}, and listed in the catalog. Your own files are never changed.`}</p> : <>
        <label><input type="checkbox" checked={app.copy} onChange={(e) => app.setCopy(e.target.checked)} />{t`Copy chosen images into the library`}</label>
        <p className="soft">{t`Your own files are never changed. Dropped images are always copied, because the browser does not tell where they were.`}</p>
      </>}
      <div className="row"><span className="push" /><button disabled={!!busy && !!dropped} onClick={close}>{t`Close`}</button></div>
    </div>
  );
}
