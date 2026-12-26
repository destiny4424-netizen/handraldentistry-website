// Handral Lab: lets the Handral Lab app read the work emailed to your dental labs.
// It only reads. It never sends, changes or deletes an email, and it only gives out emails you SENT
// to the labs below, or that hold a Helios scan link. Set-up steps: handraldentistry.com/lab/connect.html
const LABS = [/*LABS*/];

function doGet(e) {
  const days = Math.min(90, Math.max(1, Number(e && e.parameter && e.parameter.days) || 14));
  const since = Date.now() - days * 864e5, me = Session.getEffectiveUser().getEmail().toLowerCase();
  const query = 'in:sent newer_than:' + (days + 1) + 'd {"helios.sifary.com" ' + LABS.map(a => 'to:' + a).join(' ') + '}';
  const threads = GmailApp.search(query, 0, 200), withFile = {}, mails = [];
  GmailApp.search(query + ' has:attachment', 0, 200).forEach(t => { withFile[t.getId()] = true; });
  GmailApp.getMessagesForThreads(threads).forEach((list, i) => list.forEach(m => {
    if (m.isDraft() || m.isInTrash() || m.getDate().getTime() < since || !m.getFrom().toLowerCase().includes(me)) return;
    const to = m.getTo(), text = m.getPlainBody().slice(0, 3000), thread = threads[i].getId();
    if (!LABS.some(a => to.toLowerCase().includes(a)) && !text.includes('helios.sifary.com')) return;
    mails.push({ id: m.getId(), thread: thread, date: m.getDate().getTime(), to: to, subject: m.getSubject(), text: text, file: !!withFile[thread] });
  }));
  return ContentService.createTextOutput(JSON.stringify({ app: 'handral-lab-mail', mails: mails })).setMimeType(ContentService.MimeType.JSON);
}
