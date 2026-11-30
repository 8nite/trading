#!/usr/bin/env node
/**
 * check-lead-replies.js
 * Reads Cathy's inbox, checks if any leads have replied,
 * and forwards matches to herberttung@nexvision.cc
 */

const { sendEmail, receiveEmails } = require('/home/herbert/.openclaw/skills/cathy-email/scripts/index.js');
const fs = require('fs');
const path = require('path');
const { execSync } = require('child_process');

const TELEGRAM = '/home/herbert/.claude/skills/telegram-notify/scripts/send_telegram.py';

function sendTelegram(message) {
    try {
        execSync(`python3 ${TELEGRAM} ${JSON.stringify(message)}`, { stdio: 'inherit' });
    } catch (err) {
        log(`Telegram notify failed: ${err.message}`);
    }
}

const MEMORY_JSON   = '/home/herbert/.openclaw/skills/freehunter-job-search/memory.json';
const FORWARDED_LOG = '/home/herbert/work-assistance/logs/forwarded-uids.json';
const FORWARD_TO    = 'herberttung@nexvision.cc';
const INBOX_LIMIT   = 50;

function log(msg) {
    console.log(`[${new Date().toISOString()}] ${msg}`);
}

function loadForwardedUids() {
    try {
        return JSON.parse(fs.readFileSync(FORWARDED_LOG, 'utf8'));
    } catch {
        return [];
    }
}

function saveForwardedUids(uids) {
    fs.mkdirSync(path.dirname(FORWARDED_LOG), { recursive: true });
    fs.writeFileSync(FORWARDED_LOG, JSON.stringify(uids, null, 2));
}

function getLeadEmails() {
    try {
        const jobs = JSON.parse(fs.readFileSync(MEMORY_JSON, 'utf8'));
        const emails = new Map(); // email -> job info
        for (const job of jobs) {
            if (job.clientEmail) {
                emails.set(job.clientEmail.toLowerCase().trim(), {
                    jobId: job.jobId,
                    title: job.title,
                    client: job.client || 'Unknown',
                });
            }
        }
        return emails;
    } catch (err) {
        log(`ERROR loading memory.json: ${err.message}`);
        return new Map();
    }
}

function extractSenderEmail(fromField) {
    // handles "Name <email@example.com>" or "email@example.com"
    const match = fromField.match(/<([^>]+)>/) || fromField.match(/([^\s]+@[^\s]+)/);
    return match ? match[1].toLowerCase().trim() : fromField.toLowerCase().trim();
}

async function main() {
    log('=== Freehunter Lead Reply Checker ===');

    const leadEmails = getLeadEmails();
    log(`Loaded ${leadEmails.size} lead emails from memory.json`);

    if (leadEmails.size === 0) {
        log('No leads found — exiting.');
        return;
    }

    log(`Fetching last ${INBOX_LIMIT} emails from inbox...`);
    const emails = await receiveEmails(INBOX_LIMIT);
    log(`Got ${emails.length} emails`);

    const forwardedUids = loadForwardedUids();
    const newForwardedUids = [...forwardedUids];
    let forwardCount = 0;
    const replySummary = [];

    for (const email of emails) {
        const uid = String(email.uid);

        // Skip already forwarded
        if (forwardedUids.includes(uid)) {
            continue;
        }

        const senderEmail = extractSenderEmail(email.from);
        const lead = leadEmails.get(senderEmail);

        if (!lead) {
            continue; // not a known lead
        }

        log(`REPLY DETECTED from ${email.from} (Job #${lead.jobId}: ${lead.title})`);
        log(`  Subject: ${email.subject}`);
        log(`  Date: ${email.date}`);

        // Build forwarded HTML body
        const originalHtml = email.html || `<pre style="font-family:Arial;font-size:14px;">${(email.text || '').replace(/</g,'&lt;')}</pre>`;
        const forwardBody = `
<div style="font-family: Arial, sans-serif; color: #333; line-height: 1.6;">
  <div style="background:#f0f4ff;border-left:4px solid #4a6cf7;padding:12px 16px;margin-bottom:20px;border-radius:4px;">
    <strong>📬 Lead Reply Detected</strong><br>
    <strong>Job:</strong> #${lead.jobId} — ${lead.title}<br>
    <strong>Client:</strong> ${lead.client} &lt;${senderEmail}&gt;<br>
    <strong>Subject:</strong> ${email.subject}<br>
    <strong>Date:</strong> ${new Date(email.date).toLocaleString('en-HK', { timeZone: 'Asia/Hong_Kong' })} HKT
  </div>
  <div style="border-top:1px solid #eee;padding-top:16px;">
    ${originalHtml}
  </div>
</div>`;

        const forwardSubject = `[Lead Reply] ${email.subject} — ${lead.client} (Job #${lead.jobId})`;

        try {
            await sendEmail(FORWARD_TO, forwardSubject, email.text || '', forwardBody, 'cathylui@nexvision.cc');
            log(`  ✅ Forwarded to ${FORWARD_TO}`);
            newForwardedUids.push(uid);
            forwardCount++;
            replySummary.push({ client: lead.client, jobId: lead.jobId, subject: email.subject });
        } catch (err) {
            log(`  ❌ Failed to forward: ${err.message}`);
        }
    }

    saveForwardedUids(newForwardedUids);
    log(`Done — ${forwardCount} reply(ies) forwarded.`);

    const hktTime = new Date().toLocaleString('en-HK', { timeZone: 'Asia/Hong_Kong' }) + ' HKT';

    if (forwardCount > 0) {
        const lines = replySummary.map(r =>
            `• <b>${r.client}</b> replied to Job #${r.jobId}\n  "${r.subject}"`
        ).join('\n');
        sendTelegram(
            `<b>📬 Freehunter Lead ${forwardCount > 1 ? 'Replies' : 'Reply'} Detected!</b>\n` +
            `Time: ${hktTime}\n\n${lines}\n\n` +
            `Forwarded to herberttung@nexvision.cc`
        );
    } else {
        sendTelegram(
            `<b>📭 Freehunter Inbox Check</b>\n` +
            `Time: ${hktTime}\n` +
            `Checked ${emails.length} emails — no new lead replies.`
        );
    }
}

main().catch(err => {
    const hktTime = new Date().toLocaleString('en-HK', { timeZone: 'Asia/Hong_Kong' }) + ' HKT';
    console.error(`FATAL: ${err.message}`);
    try {
        execSync(`python3 ${TELEGRAM} ${JSON.stringify(`<b>❌ Lead Reply Checker Failed</b>\nTime: ${hktTime}\n<code>${err.message}</code>`)}`, { stdio: 'inherit' });
    } catch {}
    process.exit(1);
});
