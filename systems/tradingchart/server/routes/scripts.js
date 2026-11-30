import { Router } from 'express';
import { getDB } from '../db.js';
import { ObjectId } from 'mongodb';

const router = Router();

// GET /api/scripts - List all scripts
router.get('/', async (req, res) => {
  try {
    const db = getDB();
    const scripts = await db.collection('scripts')
      .find({})
      .sort({ updatedAt: -1 })
      .project({ code: 0 })
      .toArray();
    res.json(scripts);
  } catch (err) {
    res.status(500).json({ error: err.message });
  }
});

// GET /api/scripts/:id - Get script by ID
router.get('/:id', async (req, res) => {
  try {
    const db = getDB();
    const script = await db.collection('scripts').findOne({ _id: new ObjectId(req.params.id) });
    if (!script) return res.status(404).json({ error: 'Script not found' });
    res.json(script);
  } catch (err) {
    res.status(500).json({ error: err.message });
  }
});

// POST /api/scripts - Create script
router.post('/', async (req, res) => {
  try {
    const db = getDB();
    const { name, code, type } = req.body;
    if (!name || !code) {
      return res.status(400).json({ error: 'Name and code are required' });
    }

    const doc = {
      name,
      code,
      type: type || detectScriptType(code),
      createdAt: new Date(),
      updatedAt: new Date()
    };

    const result = await db.collection('scripts').insertOne(doc);
    res.json({ ...doc, _id: result.insertedId });
  } catch (err) {
    res.status(500).json({ error: err.message });
  }
});

// PUT /api/scripts/:id - Update script
router.put('/:id', async (req, res) => {
  try {
    const db = getDB();
    const { name, code, type } = req.body;
    const update = { updatedAt: new Date() };
    if (name) update.name = name;
    if (code) {
      update.code = code;
      update.type = type || detectScriptType(code);
    }

    const result = await db.collection('scripts').findOneAndUpdate(
      { _id: new ObjectId(req.params.id) },
      { $set: update },
      { returnDocument: 'after' }
    );

    if (!result) return res.status(404).json({ error: 'Script not found' });
    res.json(result);
  } catch (err) {
    res.status(500).json({ error: err.message });
  }
});

// DELETE /api/scripts/:id - Delete script
router.delete('/:id', async (req, res) => {
  try {
    const db = getDB();
    const result = await db.collection('scripts').deleteOne({ _id: new ObjectId(req.params.id) });
    if (result.deletedCount === 0) return res.status(404).json({ error: 'Script not found' });
    res.json({ success: true });
  } catch (err) {
    res.status(500).json({ error: err.message });
  }
});

function detectScriptType(code) {
  if (/strategy\s*\(/.test(code) || /strategy\./.test(code)) return 'strategy';
  return 'indicator';
}

export default router;
