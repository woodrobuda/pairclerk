// Copyright 2026 Roy Woods
// Research and educational use only (Apache-2.0). Synthetic data only. Not a clinical MPI. Not MatchWare.
// Independent Fellegi-Sunter-style design. Automatic linking stays off.
// The matcher never calls an AI model.
#![allow(
    clippy::too_many_arguments,
    clippy::result_large_err,
    clippy::type_complexity
)]

pub mod ai;
pub mod blocking;
pub mod calibration;
pub mod compare;
pub mod config;
pub mod crypto;
pub mod evaluate;
pub mod evidence_policy;
pub mod identifier_quality;
pub mod models;
pub mod normalize;
pub mod repository;
pub mod review_console;
pub mod synthetic;
pub mod transport;
pub mod web;
pub mod workflow;

pub use config::{MatchConfig, ALGORITHM_VERSION, DEFAULT_CONFIG};
pub use models::Person;
