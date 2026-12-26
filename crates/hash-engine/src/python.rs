use crate::{
    benchmark_hash_files as rust_benchmark_hash_files,
    benchmark_hash_files_single as rust_benchmark_hash_files_single,
    canonical_jcs as rust_canonical_jcs, hash_files_sha256 as rust_hash_files_sha256,
    merkle_leaf_hash_v1 as rust_merkle_leaf_hash_v1, merkle_root_v1 as rust_merkle_root_v1,
    merkle_tree_summary_v1 as rust_merkle_tree_summary_v1,
    sha256_canonical_jcs as rust_sha256_canonical_jcs, HashEngineError,
};
use pyo3::exceptions::PyValueError;
use pyo3::prelude::*;
use pyo3::types::{PyDict, PyList};
use std::path::PathBuf;

fn to_py_err(err: HashEngineError) -> PyErr {
    PyValueError::new_err(err.to_string())
}

/// Accepts `str`, `os.PathLike`, a mapping with key `"path"`, or an object with attribute `.path`.
fn extract_input_path(item: &Bound<'_, PyAny>) -> PyResult<String> {
    if let Ok(s) = item.extract::<String>() {
        return Ok(s);
    }
    if let Ok(p) = item.extract::<PathBuf>() {
        return p
            .into_os_string()
            .into_string()
            .map_err(|_| PyValueError::new_err("non-UTF-8 file path is not supported"));
    }
    if let Ok(dict) = item.downcast::<PyDict>() {
        if let Some(val) = dict.get_item("path")? {
            return extract_input_path(&val);
        }
    }
    if let Ok(attr) = item.getattr("path") {
        return extract_input_path(&attr);
    }
    Err(PyValueError::new_err(
        "each path item must be a str, PathLike, dict with 'path', or object with '.path'",
    ))
}

fn extract_paths(items: Vec<Bound<'_, PyAny>>) -> PyResult<Vec<String>> {
    items.iter().map(extract_input_path).collect()
}

#[pyfunction]
#[pyo3(signature = (paths, workers=None))]
fn hash_files_sha256<'py>(
    py: Python<'py>,
    paths: Vec<Bound<'py, PyAny>>,
    workers: Option<usize>,
) -> PyResult<Bound<'py, PyList>> {
    let path_strings = extract_paths(paths)?;
    let results = py
        .allow_threads(|| rust_hash_files_sha256(&path_strings, workers))
        .map_err(to_py_err)?;

    let py_list = PyList::empty(py);
    for r in results {
        let dict = PyDict::new(py);
        dict.set_item("path", r.path)?;
        dict.set_item("size_bytes", r.size_bytes)?;
        dict.set_item("sha256", r.sha256)?;
        dict.set_item("io_time_ms", r.io_time_ms)?;
        dict.set_item("hash_time_ms", r.hash_time_ms)?;
        dict.set_item("error", r.error)?;
        py_list.append(dict)?;
    }
    Ok(py_list)
}

#[pyfunction]
#[pyo3(signature = (paths, algorithm, workers=None))]
fn benchmark_hash_files_single<'py>(
    py: Python<'py>,
    paths: Vec<Bound<'py, PyAny>>,
    algorithm: &str,
    workers: Option<usize>,
) -> PyResult<Bound<'py, PyList>> {
    let path_strings = extract_paths(paths)?;
    let alg = algorithm.to_owned();
    let results = py
        .allow_threads(|| rust_benchmark_hash_files_single(&path_strings, &alg, workers))
        .map_err(to_py_err)?;

    let py_list = PyList::empty(py);
    for r in results {
        let dict = PyDict::new(py);
        dict.set_item("path", r.path)?;
        dict.set_item("algorithm", r.algorithm)?;
        dict.set_item("size_bytes", r.size_bytes)?;
        dict.set_item("digest", r.digest)?;
        dict.set_item("io_time_ms", r.io_time_ms)?;
        dict.set_item("hash_time_ms", r.hash_time_ms)?;
        dict.set_item("total_time_ms", r.total_time_ms)?;
        dict.set_item("error", r.error)?;
        py_list.append(dict)?;
    }
    Ok(py_list)
}

#[pyfunction]
#[pyo3(signature = (paths, algorithms, workers=None))]
fn benchmark_hash_files<'py>(
    py: Python<'py>,
    paths: Vec<Bound<'py, PyAny>>,
    algorithms: Vec<String>,
    workers: Option<usize>,
) -> PyResult<Bound<'py, PyList>> {
    let path_strings = extract_paths(paths)?;
    let results = py
        .allow_threads(|| rust_benchmark_hash_files(&path_strings, &algorithms, workers))
        .map_err(to_py_err)?;

    let py_list = PyList::empty(py);
    for r in results {
        let dict = PyDict::new(py);
        dict.set_item("path", r.path)?;
        dict.set_item("algorithm", r.algorithm)?;
        dict.set_item("size_bytes", r.size_bytes)?;
        dict.set_item("digest", r.digest)?;
        dict.set_item("io_time_ms", r.io_time_ms)?;
        dict.set_item("hash_time_ms", r.hash_time_ms)?;
        dict.set_item("total_time_ms", r.total_time_ms)?;
        dict.set_item("error", r.error)?;
        py_list.append(dict)?;
    }
    Ok(py_list)
}

#[pyfunction]
fn canonical_jcs(json_str: &str) -> PyResult<String> {
    rust_canonical_jcs(json_str).map_err(to_py_err)
}

#[pyfunction]
fn sha256_canonical_jcs(json_str: &str) -> PyResult<String> {
    rust_sha256_canonical_jcs(json_str).map_err(to_py_err)
}

#[pyfunction]
fn merkle_leaf_hash_v1(entry_json: &str) -> PyResult<String> {
    rust_merkle_leaf_hash_v1(entry_json).map_err(to_py_err)
}

#[pyfunction]
fn merkle_root_v1(py: Python<'_>, entries_json: &str) -> PyResult<String> {
    let owned = entries_json.to_owned();
    py.allow_threads(|| rust_merkle_root_v1(&owned))
        .map_err(to_py_err)
}

#[pyfunction]
fn merkle_tree_summary_v1<'py>(
    py: Python<'py>,
    entries_json: &str,
) -> PyResult<Bound<'py, PyDict>> {
    let owned = entries_json.to_owned();
    let summary = py
        .allow_threads(|| rust_merkle_tree_summary_v1(&owned))
        .map_err(to_py_err)?;

    let dict = PyDict::new(py);
    dict.set_item("merkle_schema_version", summary.merkle_schema_version)?;
    dict.set_item("leaf_count", summary.leaf_count)?;
    dict.set_item("tree_height", summary.tree_height)?;
    dict.set_item("root", summary.root)?;
    dict.set_item("leaf_hashes", summary.leaf_hashes)?;
    Ok(dict)
}

#[pymodule]
pub fn mvm_hash_engine(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_function(wrap_pyfunction!(hash_files_sha256, m)?)?;
    m.add_function(wrap_pyfunction!(benchmark_hash_files_single, m)?)?;
    m.add_function(wrap_pyfunction!(benchmark_hash_files, m)?)?;
    m.add_function(wrap_pyfunction!(canonical_jcs, m)?)?;
    m.add_function(wrap_pyfunction!(sha256_canonical_jcs, m)?)?;
    m.add_function(wrap_pyfunction!(merkle_leaf_hash_v1, m)?)?;
    m.add_function(wrap_pyfunction!(merkle_root_v1, m)?)?;
    m.add_function(wrap_pyfunction!(merkle_tree_summary_v1, m)?)?;
    Ok(())
}
