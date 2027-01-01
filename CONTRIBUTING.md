This github issues page is primarily for reporting bugs in modelx/spyder-modelx or requesting new features, 
but users may ask questions to troubleshoot problems that they're having using modelx/spyder-modelx.

If you would like to post a question for troubleshooting, follow the guidelines below:

* Before posting an issue, make efforts to solve the issue on your own, by careflully examining code and error messages, or by searching on the web for example.
* Before posting an issue, make sure the isue is specific to modelx or spyder-modelx.
* Make sure the title of your issue represents your question well. 
* Make sure you describe your issue in detail so that others can understand exactly what trouble you're having.
* Adding sample code or error messages will greatly help illustrating your trouble.
* When inserting code or error messages in your commnets, format the code or errors using Markdown markups.
* Do not ask more than one question in one issue. If you have multiple issues, open a new issue for each of them. 
* Do not keep adding comments to a tread that is not relevant to your question. 

## Working on the code

The package metadata, the development dependencies and the configuration of pytest are all in `pyproject.toml`.
The development dependencies are [dependency groups](https://packaging.python.org/en/latest/specifications/dependency-groups/), which need pip 25.1 or later.
In a clone of the repository, install modelx in editable mode together with a group:

```
python -m pip install --upgrade pip
python -m pip install -e . --group dev
```

| Group | What it is for |
| --- | --- |
| `test` | The tests: `pytest modelx/tests` |
| `test-freethreaded` | The tests of the exported models on free-threaded Python, as in the `free-threaded` job of the CI |
| `docs` | The documentation: `make -C doc html` |
| `dev` | All of the above, and building the distributions: `python -m build` |
