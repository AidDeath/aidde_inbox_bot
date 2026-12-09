import asyncio

# OCR и распознавание голоса тяжёлые: на сервере с 1 ГБ RAM выполняются по очереди.
HEAVY = asyncio.Lock()
