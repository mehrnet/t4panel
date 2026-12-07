//! Static or opt-in root-owned, atomically replaceable database bindings.
use crate::database_registry_file::DynamicRegistry;
use axum::http::StatusCode;
use sqlx::mysql::MySqlConnectOptions;
use std::{
    collections::{HashMap, HashSet},
    fs::File,
    path::Path,
    sync::Arc,
};

pub(crate) struct Snapshot {
    pub(crate) connections: HashMap<String, MySqlConnectOptions>,
    pub(crate) editable_bots: HashSet<String>,
}

pub(crate) enum Registry {
    Static(Arc<Snapshot>),
    Dynamic(DynamicRegistry),
}

impl Registry {
    pub(crate) fn from_env(
        raw: Option<&str>,
        path: Option<&Path>,
    ) -> Result<Self, Box<dyn std::error::Error>> {
        match (raw, path) {
            (Some(raw), None) => {
                let connections = crate::database_import::load_connections(raw)?;
                let editable_bots = crate::database_edit_config::from_env(&connections)?;
                Ok(Self::Static(Arc::new(Snapshot {
                    connections,
                    editable_bots,
                })))
            }
            (None, Some(path)) => {
                if std::env::var_os("T4PANEL_AGENT_DATABASE_EDIT_BOT").is_some()
                    || std::env::var_os("T4PANEL_AGENT_DATABASE_EDIT_BOTS").is_some()
                {
                    return Err("dynamic and static database write configuration conflict".into());
                }
                if std::env::var_os("T4PANEL_AGENT_MUTATION_FENCE_ROOT").is_none() {
                    return Err("dynamic database registry requires mutation fences".into());
                }
                if !crate::mutation_fence_seal::required()? {
                    return Err("dynamic database registry requires sealed mutation fences".into());
                }
                let registry = DynamicRegistry::new(path)?;
                registry.snapshot()?;
                Ok(Self::Dynamic(registry))
            }
            _ => Err("invalid database configuration".into()),
        }
    }

    pub(crate) fn snapshot(&self) -> Result<Arc<Snapshot>, StatusCode> {
        match self {
            Self::Static(snapshot) => Ok(Arc::clone(snapshot)),
            Self::Dynamic(registry) => registry
                .snapshot()
                .map_err(|_| StatusCode::SERVICE_UNAVAILABLE),
        }
    }

    /// The provisioning writer must hold this bot's exclusive fence while
    /// replacing the file. Recheck after the request takes its shared fence.
    pub(crate) fn ensure_write_snapshot(
        &self,
        snapshot: &Arc<Snapshot>,
        fence: &Option<File>,
    ) -> Result<(), StatusCode> {
        if matches!(self, Self::Dynamic(_)) {
            if fence.is_none() {
                return Err(StatusCode::SERVICE_UNAVAILABLE);
            }
            if !Arc::ptr_eq(snapshot, &self.snapshot()?) {
                return Err(StatusCode::CONFLICT);
            }
        }
        Ok(())
    }
}
