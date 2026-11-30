
import { runTechnicalsJob } from '../jobs/technicals.js';

runTechnicalsJob()
  .then(() => process.exit(0))
  .catch((err) => {
    console.error(err);
    process.exit(1);
  });
