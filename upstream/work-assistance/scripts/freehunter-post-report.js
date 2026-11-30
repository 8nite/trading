#!/usr/bin/env node
/**
 * freehunter-post-report.js
 * Compares memory.json before/after a freehunter-job-search run,
 * finds newly sent jobs, and sends each email body summary via Telegram.
 *
 * Usage: node freehunter-post-report.js <snapshot-file>
 */

const fs   = require('fs');
const { execSync } = require('child_process');

const MEMORY_JSON    = '/home/herbert/.openclaw/skills/freehunter-job-search/memory.json';
const TELEGRAM       = '/home/herbert/.claude/skills/telegram-notify/scripts/send_telegram.py';
const SNAPSHOT_FILE  = process.argv[2];

if (!SNAPSHOT_FILE) {
    console.error('Usage: node freehunter-post-report.js <snapshot-file>');
    process.exit(1);
}

function sendTelegram(message) {
    try {
        execSync(`python3 ${TELEGRAM} ${JSON.stringify(message)}`, { stdio: 'inherit' });
    } catch (e) {
        console.error('Telegram failed:', e.message);
    }
}

function buildEmailPreview(job) {
    const title    = job.title || '(untitled)';
    const client   = job.client || 'Hiring Manager';
    const budget   = job.budget || 'N/A';
    const location = job.location || 'N/A';
    const duration = job.duration || 'N/A';
    const desc     = job.description
        ? job.description.substring(0, 300) + (job.description.length > 300 ? '…' : '')
        : '(no description)';

    return [
        `<b>📧 Email Sent to: ${job.clientEmail}</b>`,
        `<b>Job:</b> #${job.jobId} — ${title}`,
        `<b>Client:</b> ${client}`,
        `<b>Budget:</b> ${budget} | <b>Duration:</b> ${duration} | <b>Location:</b> ${location}`,
        ``,
        `<b>Job Description:</b>`,
        `<i>${desc}</i>`,
        ``,
        `<b>Email Subject:</b>`,
        `🚀 Application: ${title} - 10+ Years Exp in Web/App/AI Solutions`,
        ``,
        `<b>Email Body (summary):</b>`,
        `Dear ${client},`,
        `I saw your posting for <b>${title}</b> on Freehunter and I'm very interested to apply!`,
        ``,
        `<b>Why Nexvision?</b>`,
        `✅ Full-Stack Expertise: Web &amp; App Development, UI/UX, AI Integration`,
        `✅ Proven Quality: scalable, high-performance systems`,
        `✅ Reliable Partner: committed from day one`,
        ``,
        `We are highly suitable for your requirements. Please visit nexvision.cc for our work.`,
        ``,
        `Best regards, Cathy Lui | Digital Principal Engineer | Nexvision | +852 6110 8487`,
    ].join('\n');
}

// Load snapshot (jobs sent before this run)
let before = [];
try {
    before = JSON.parse(fs.readFileSync(SNAPSHOT_FILE, 'utf8'));
} catch {
    console.error('Could not read snapshot file:', SNAPSHOT_FILE);
    process.exit(1);
}

// Load current memory.json
let after = [];
try {
    after = JSON.parse(fs.readFileSync(MEMORY_JSON, 'utf8'));
} catch {
    console.error('Could not read memory.json');
    process.exit(1);
}

const beforeSentIds = new Set(before.filter(j => j.status === 'sent').map(j => j.jobId));
const newlySent = after.filter(j => j.status === 'sent' && !beforeSentIds.has(j.jobId));

const hktTime = new Date().toLocaleString('en-HK', { timeZone: 'Asia/Hong_Kong' }) + ' HKT';

if (newlySent.length === 0) {
    sendTelegram(
        `<b>🚀 Freehunter Job Search Done</b>\n` +
        `Time: ${hktTime}\n\n` +
        `No new applications sent this run (all pending jobs may need emails or rate limit active).`
    );
} else {
    // Send header summary first
    const titles = newlySent.map(j => `• #${j.jobId} ${j.title} → ${j.clientEmail}`).join('\n');
    sendTelegram(
        `<b>🚀 Freehunter Job Search Done</b>\n` +
        `Time: ${hktTime}\n` +
        `<b>${newlySent.length} application(s) sent:</b>\n\n${titles}`
    );

    // Send individual email body for each job
    for (const job of newlySent) {
        const preview = buildEmailPreview(job);
        sendTelegram(preview);
    }
}
