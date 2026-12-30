// Handral Lab: lets the Handral Lab app read the DEXIS scans that the clinic laptop puts in
// your Google Drive folder "Handral Lab - DEXIS cases".
// It only reads. It never changes or deletes a file, and it only reads the newest
// handral-lab-dexis-cases-....json file in that one folder. Set-up steps: handraldentistry.com/lab/dexis.html
const FOLDER = 'Handral Lab - DEXIS cases';

function doGet() {
  const out = { app: 'handral-lab-dexis', patients: [], cases: [], saved: '' };
  const folders = DriveApp.getFoldersByName(FOLDER);
  if (!folders.hasNext()) return reply(Object.assign(out, { error: 'Folder "' + FOLDER + '" not found' }));
  const files = folders.next().getFiles();
  let newest = null;
  while (files.hasNext()) {
    const f = files.next();
    if (!/^handral-lab-dexis-cases-.*\.json$/.test(f.getName()) || /TEST/i.test(f.getName())) continue;
    if (!newest || f.getDateCreated() > newest.getDateCreated()) newest = f;
  }
  if (newest) {
    const b = JSON.parse(newest.getBlob().getDataAsString('UTF-8'));
    if (b && b.app === 'handral-lab' && b.docs) {
      out.patients = b.docs.patients || [];
      out.cases = b.docs.cases || [];
      out.saved = b.saved || '';
    }
  }
  return reply(out);
}

function reply(o) {
  return ContentService.createTextOutput(JSON.stringify(o)).setMimeType(ContentService.MimeType.JSON);
}
