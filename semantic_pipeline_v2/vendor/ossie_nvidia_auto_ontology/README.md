# Vendored: Apache Ossie converter for NVIDIA Auto Ontology

Two files are copied unchanged from the Apache Ossie converters repository.

- Repository: https://github.com/apache/ossie-converters
- Path: `nvidia/src/ossie_nvidia_auto_ontology/ontology.py` and `native_converter.py`
- Commit: `cb4b46b97bcdb9f2685ef2f7023b9134a4426da2`
- Licence: Apache License 2.0. `LICENSE` and `NOTICE` here are the repository's own files.

Pipeline B uses one function, `ontology.build_ontology_documents(semantic_model)`, as the rule-built
table-side skeleton of the ontology (`semantic_pipeline_v2/ontology.py`, variant `skeleton`).
`native_converter.py` is copied whole because `ontology.py` imports from it. It needs PyYAML and sqlglot,
both already in `requirements-v2.lock`. `__init__.py` is ours and empty. Do not edit the two upstream files;
replace them from a newer commit instead.
