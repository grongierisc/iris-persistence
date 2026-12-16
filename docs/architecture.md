# Architecture

The project has one core dependency direction:

```text
models / query / schema / migrations / scaffold / advanced storage
                              |
                              v
                     Runtime protocol
                              |
                              v
               internal IRIS wrapper backend
```

Domain algorithms request semantic operations from `Runtime`: object persistence, field and
collection access, managed DBAPI connections, transactions, status validation, and compilation.
They do not import `iris`, inspect wrapper state, or branch on Embedded versus Native.

`configure_runtime()` gives the immutable `RuntimeConfig` to the wrapper, lets the wrapper perform
automatic backend selection, constructs `IRISRuntime`, and atomically installs that single runtime
in the registry. Custom applications and tests may install any structurally compatible runtime.

The public product center is models, CRUD/query, runtime configuration, and managed schema.
Migrations, reverse scaffolding, and advanced storage are secondary orchestration layers. They are
shipped together but imported explicitly from their own namespaces.

The boundary is the `iris_persistence/runtime/` package. `runtime/__init__.py` holds the public
`Runtime` protocol, `RuntimeConfig`, and `configure_runtime()`; the private `runtime/_backend.py` is
the only module that imports the `iris` wrapper. Runtime exceptions (`RuntimeOperationError`,
`RuntimeStatusError`, ...) are defined in `iris_persistence.errors`, which imports nothing from
the package, and are re-exported from `iris_persistence.runtime`.

Architecture tests reject wrapper imports, backend literals, and wrapper object internals outside
the runtime boundary and dedicated backend tests.
