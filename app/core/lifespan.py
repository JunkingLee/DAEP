from contextlib import asynccontextmanager


def build_lifespan(bootstrap):
    @asynccontextmanager
    async def lifespan(app):
        bootstrap()
        yield

    return lifespan
