# MongoDB Credentials — TradingChart

## Database
- **Database**: `tradingchart`
- **User**: `tradingchart_user`
- **Password**: `TcH4rt2024Secure`
- **Role**: readWrite on `tradingchart`

## Connection String
```
mongodb://tradingchart_user:<password>@mongodb-0.nexvision.cc:27017,mongodb-1.nexvision.cc:27018,mongodb-2.nexvision.cc:27019,mongodb-3.nexvision.cc:27020,mongodb-4.nexvision.cc:27021/tradingchart?replicaSet=rs0&authSource=tradingchart
```

## Collections
| Collection | Purpose |
|---|---|
| `ohlc_data` | 1-minute OHLC bars (instrument, timestamp, open, high, low, close, volume) |
| `instruments` | Instrument metadata (symbol, name) |
| `scripts` | User Pine Scripts (name, code, type) |

## Admin Connection (for reference)
```
mongodb://admin:<password>@mongodb-0.nexvision.cc:27017,mongodb-1.nexvision.cc:27018,mongodb-2.nexvision.cc:27019,mongodb-3.nexvision.cc:27020,mongodb-4.nexvision.cc:27021/admin?replicaSet=rs0
```
