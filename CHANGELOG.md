## [4.29.5](https://github.com/ExaDev/github-runner/compare/v4.29.4...v4.29.5) (2027-01-01)

### Bug Fixes

* **tart:** stop additional instances when the role is disabled ([34c2a65](https://github.com/ExaDev/github-runner/commit/34c2a65c19e48a7ccb0a3580840fc4d27fa489af))

## [4.29.4](https://github.com/ExaDev/github-runner/compare/v4.29.3...v4.29.4) (2027-01-01)

### Bug Fixes

* **cluster:** bound every read of a Docker daemon's containers ([db2b78b](https://github.com/ExaDev/github-runner/commit/db2b78b7aff13688d0062583f79755cbba51de60))

### Tests

* **cluster:** give the network plays the Docker read timeout ([9b02641](https://github.com/ExaDev/github-runner/commit/9b0264196af25ee1572e8990ae317a4a71d123c4))

## [4.29.3](https://github.com/ExaDev/github-runner/compare/v4.29.2...v4.29.3) (2027-01-01)

### Bug Fixes

* **host-agent:** pass the role user no more groups than the system takes ([3153cd8](https://github.com/ExaDev/github-runner/commit/3153cd886a9883906f1c7cab4ea8af3a73098136))

## [4.29.2](https://github.com/ExaDev/github-runner/compare/v4.29.1...v4.29.2) (2026-12-31)

### Bug Fixes

* **cluster:** give a host the Kubernetes client before it labels its node ([a8755d6](https://github.com/ExaDev/github-runner/commit/a8755d6b50ace63a568e8391ab00c3bfe298ca58))

## [4.29.1](https://github.com/ExaDev/github-runner/compare/v4.29.0...v4.29.1) (2026-12-31)

### Bug Fixes

* **host-agent:** check a voter after its recreate whatever read fails ([8714e9f](https://github.com/ExaDev/github-runner/commit/8714e9f8aa7fd266af4272548bde6439e1194ade)), closes [ExaDev/github-runner#465](https://github.com/ExaDev/github-runner/issues/465)

## [4.29.0](https://github.com/ExaDev/github-runner/compare/v4.28.0...v4.29.0) (2026-12-31)

### Features

* **host-agent:** refuse a move or resize, not the settings for one ([ede083b](https://github.com/ExaDev/github-runner/commit/ede083b8a9231df4a4d3b65ba5424a538b0e7967)), closes [ExaDev/github-runner#465](https://github.com/ExaDev/github-runner/issues/465)

### Tests

* **host-agent:** review the reads that find a move or resize ([638c4c6](https://github.com/ExaDev/github-runner/commit/638c4c66d5f4a2507fc1585042188a7ca9b17ef9)), closes [ExaDev/github-runner#465](https://github.com/ExaDev/github-runner/issues/465)

## [4.28.0](https://github.com/ExaDev/github-runner/compare/v4.27.0...v4.28.0) (2026-12-31)

### Features

* **cluster:** reserve system memory on a native agent too ([27d314a](https://github.com/ExaDev/github-runner/commit/27d314ae94ab6a09c84d70adba86c0bef63d3d1e))

## [4.27.0](https://github.com/ExaDev/github-runner/compare/v4.26.8...v4.27.0) (2026-12-31)

### Features

* **fleet-role:** hold a decision after a host agent's restart ([b54d40c](https://github.com/ExaDev/github-runner/commit/b54d40cb761ed17de29dcd87e34044e0f527f50a)), closes [ExaDev/github-runner#465](https://github.com/ExaDev/github-runner/issues/465)
* **host-agent:** apply to servers under the role controller ([4783e18](https://github.com/ExaDev/github-runner/commit/4783e18a9147e50a5af403695e9985db17681cd4)), closes [ExaDev/github-runner#465](https://github.com/ExaDev/github-runner/issues/465)

### Bug Fixes

* **host-agent:** give the Lease back on a host with no Ansible ([530ddf8](https://github.com/ExaDev/github-runner/commit/530ddf8c95fbf27d2bc568e502f98dd67b08540b)), closes [ExaDev/github-runner#403](https://github.com/ExaDev/github-runner/issues/403)
* **host-agent:** keep the Lease of a failed recreate no longer than needed ([9d5b2ec](https://github.com/ExaDev/github-runner/commit/9d5b2ec49303e633171f10e3feda03b93c3e9db7)), closes [ExaDev/github-runner#465](https://github.com/ExaDev/github-runner/issues/465)
* **host-agent:** read a long answer through the container whole ([c30c19e](https://github.com/ExaDev/github-runner/commit/c30c19e1a60aff7c381c617a51a1090fc438ca42)), closes [ExaDev/github-runner#465](https://github.com/ExaDev/github-runner/issues/465)
* **host-agent:** read the role controller's setting from the state ([c4562af](https://github.com/ExaDev/github-runner/commit/c4562af9cd57783ddf1a03691227108778281d3a)), closes [ExaDev/github-runner#465](https://github.com/ExaDev/github-runner/issues/465)
* **host-agent:** read what the Compose files depend on before a restart ([9f14612](https://github.com/ExaDev/github-runner/commit/9f1461258fffa37100f99e51c4ef2bcdc61492d6)), closes [ExaDev/github-runner#465](https://github.com/ExaDev/github-runner/issues/465)
* **host-agent:** say why the nodes could not be read ([10efd04](https://github.com/ExaDev/github-runner/commit/10efd04403c939a774c1359ec2e85aae32f317ff)), closes [ExaDev/github-runner#465](https://github.com/ExaDev/github-runner/issues/465)

### Documentation

* **host-agent:** cover servers under the role controller ([ec681e6](https://github.com/ExaDev/github-runner/commit/ec681e6368544320e21d9ff754b4690f1b6a2af8)), closes [ExaDev/github-runner#465](https://github.com/ExaDev/github-runner/issues/465)

### Tests

* **mesh:** allow for a candidate that reaches no API mid-switch ([fc88bcb](https://github.com/ExaDev/github-runner/commit/fc88bcbd42abf874defc6ab708c7e5ced19dc78a)), closes [ExaDev/github-runner#465](https://github.com/ExaDev/github-runner/issues/465)
* **mesh:** run the host agent on real servers and beside a swap ([ed2ea9f](https://github.com/ExaDev/github-runner/commit/ed2ea9f9d8106233b0d779ecf5e4371c25c6ba91)), closes [ExaDev/github-runner#465](https://github.com/ExaDev/github-runner/issues/465)
* **role-actuator:** read the scripts from the file that places them ([9373c4a](https://github.com/ExaDev/github-runner/commit/9373c4a697c71904afe90bba35552cf9e333eeff)), closes [ExaDev/github-runner#465](https://github.com/ExaDev/github-runner/issues/465)

### Continuous Integration

* **mesh:** start the host agent scenarios first ([78cb1fb](https://github.com/ExaDev/github-runner/commit/78cb1fbd8dd06fddc7766a8018d7d65b6f7c3c25))

## [4.26.8](https://github.com/ExaDev/github-runner/compare/v4.26.7...v4.26.8) (2026-12-31)

### Bug Fixes

* **tart-runner:** do not count the wait for a job against its timeout ([8ee2c75](https://github.com/ExaDev/github-runner/commit/8ee2c75bb744ca7a4952c6e010825b6ba26fb1b5))
* **tart-runner:** keep a failed token mint away from the job and the cleanup ([62c1158](https://github.com/ExaDev/github-runner/commit/62c115810409eba31bb9f3c660c2ff95b07db808))
* **tart-runner:** withdraw an idle runner the disk has no room for ([d98a67c](https://github.com/ExaDev/github-runner/commit/d98a67c387cc0371e62c636e23cf92823211e2aa))

### Tests

* **tart-runner:** fail token minting after registration for real ([2c29b6e](https://github.com/ExaDev/github-runner/commit/2c29b6e0e529b15cf5578b077bdd3e5e2859244e))

## [4.26.7](https://github.com/ExaDev/github-runner/compare/v4.26.6...v4.26.7) (2026-12-31)

### Performance Improvements

* **arc:** stop deep-copying Ansible's lazy containers when rendering scale sets ([1f271c7](https://github.com/ExaDev/github-runner/commit/1f271c721445f789f244e8d44b2eaebb0d678c49)), closes [ExaDev/github-runner#434](https://github.com/ExaDev/github-runner/issues/434)

## [4.26.6](https://github.com/ExaDev/github-runner/compare/v4.26.5...v4.26.6) (2026-12-31)

### Bug Fixes

* **cluster:** run the host agent's Ansible in a locale the host has ([8c30051](https://github.com/ExaDev/github-runner/commit/8c30051e7a39dddaa153e4172b6b24ac659e430c)), closes [ExaDev/github-runner#403](https://github.com/ExaDev/github-runner/issues/403)

## [4.26.5](https://github.com/ExaDev/github-runner/compare/v4.26.4...v4.26.5) (2026-12-31)

### Bug Fixes

* **cluster:** give the host agent the API addresses it can reach ([76b7b06](https://github.com/ExaDev/github-runner/commit/76b7b068787f52a1169a794f3a68f073a267f33a)), closes [ExaDev/github-runner#403](https://github.com/ExaDev/github-runner/issues/403)

## [4.26.4](https://github.com/ExaDev/github-runner/compare/v4.26.3...v4.26.4) (2026-12-31)

### Bug Fixes

* **tart-runner:** refuse a VM only for declared disk need ([1829d5e](https://github.com/ExaDev/github-runner/commit/1829d5e14bfb23c8fc8cd4ff6725a078a8063ea8))

## [4.26.3](https://github.com/ExaDev/github-runner/compare/v4.26.2...v4.26.3) (2026-12-30)

### Documentation

* **arc:** name the files that now install scale sets ([79b7632](https://github.com/ExaDev/github-runner/commit/79b7632770dbb35a24bd0cfbb613f2474a3c646b))

## [4.26.2](https://github.com/ExaDev/github-runner/compare/v4.26.1...v4.26.2) (2026-12-30)

### Tests

* **fleet-role:** stop the late probe only once it is pausing ([7c42009](https://github.com/ExaDev/github-runner/commit/7c4200955842378f7d04a3991fd2009d075c7f44))

## [4.26.1](https://github.com/ExaDev/github-runner/compare/v4.26.0...v4.26.1) (2026-12-30)

### Bug Fixes

* **arc:** end task names with their templates ([07afdc1](https://github.com/ExaDev/github-runner/commit/07afdc189ba2336d3c6c9ac1f85eff01900f43bf))
* **arc:** pass the batched calls lists, not the text of lists ([7eef5fc](https://github.com/ExaDev/github-runner/commit/7eef5fc324047f61e217fc0177e5aa9c625ce4a3))

### Performance Improvements

* **arc:** apply scale sets in batches so a pass costs what its releases cost ([939da5e](https://github.com/ExaDev/github-runner/commit/939da5e23432049c709d8490ba3f9afc65010288)), closes [ExaDev/github-runner#434](https://github.com/ExaDev/github-runner/issues/434)

### Tests

* **arc:** measure what a pass costs per scale set ([de066dc](https://github.com/ExaDev/github-runner/commit/de066dce32783bee44e316a9b66dd026320bccce))
* **arc:** read batched calls object by object and keep the deploy Lease ([f09c4e5](https://github.com/ExaDev/github-runner/commit/f09c4e5b187d25d44d85425786c5b7fe6afda47a))

## [4.26.0](https://github.com/ExaDev/github-runner/compare/v4.25.0...v4.26.0) (2026-12-30)

### Features

* **cluster:** let the host agent apply and restart a native agent node ([1b88278](https://github.com/ExaDev/github-runner/commit/1b8827861797b80761f75f482f2fa72e071f6269)), closes [ExaDev/github-runner#403](https://github.com/ExaDev/github-runner/issues/403)

### Tests

* **cluster:** ignore the version read fact gathering makes of systemctl ([7399069](https://github.com/ExaDev/github-runner/commit/739906901deb50f286c196fc609910ea12cf1fa4)), closes [ExaDev/github-runner#403](https://github.com/ExaDev/github-runner/issues/403)
* **cluster:** restart a real native agent through the host agent's own code ([e8e6a21](https://github.com/ExaDev/github-runner/commit/e8e6a21d14db396a6be5081916c4b7b82f063cb5)), closes [ExaDev/github-runner#403](https://github.com/ExaDev/github-runner/issues/403)

## [4.25.0](https://github.com/ExaDev/github-runner/compare/v4.24.1...v4.25.0) (2026-12-30)

### Features

* **cluster:** let the host agent report on a native agent node ([853794a](https://github.com/ExaDev/github-runner/commit/853794ab5cf9c3fa4246ab123146d49358603822)), closes [ExaDev/github-runner#403](https://github.com/ExaDev/github-runner/issues/403)

## [4.24.1](https://github.com/ExaDev/github-runner/compare/v4.24.0...v4.24.1) (2026-12-30)

### Bug Fixes

* **cluster:** keep a host agent update within its major version ([92af2d2](https://github.com/ExaDev/github-runner/commit/92af2d2beaeb34be9a4d0aa830a9423bfbf76194)), closes [ExaDev/github-runner#403](https://github.com/ExaDev/github-runner/issues/403)

## [4.24.0](https://github.com/ExaDev/github-runner/compare/v4.23.0...v4.24.0) (2026-12-30)

### Features

* **cluster:** let the host agent take up a newer release from GitHub ([600a874](https://github.com/ExaDev/github-runner/commit/600a874421d1355b5d4e98b01926c7eb60f6b72a)), closes [ExaDev/github-runner#465](https://github.com/ExaDev/github-runner/issues/465)

## [4.23.0](https://github.com/ExaDev/github-runner/compare/v4.22.0...v4.23.0) (2026-12-30)

### Features

* **cluster:** let the host agent recreate its node's container, one host at a time ([eeb89bb](https://github.com/ExaDev/github-runner/commit/eeb89bb16a35a131411bb2e5cd96e4223c12660e)), closes [ExaDev/github-runner#403](https://github.com/ExaDev/github-runner/issues/403)

### Bug Fixes

* **cluster:** recheck before a recreate and free a node left cordoned ([53944b2](https://github.com/ExaDev/github-runner/commit/53944b247cfb54d4218bdf85b7e5a07ec683c478)), closes [ExaDev/github-runner#403](https://github.com/ExaDev/github-runner/issues/403)
* **cluster:** say why a command on the node failed ([39c4dcd](https://github.com/ExaDev/github-runner/commit/39c4dcd9d975d523936fdb2e1e4dc7bcbc058430)), closes [ExaDev/github-runner#403](https://github.com/ExaDev/github-runner/issues/403)
* **cluster:** wait out an API that is not up yet in the access check ([825c875](https://github.com/ExaDev/github-runner/commit/825c87587d8d2bc222a15907a2a62c395874dbfc)), closes [ExaDev/github-runner#403](https://github.com/ExaDev/github-runner/issues/403)
* **cluster:** work out the Compose files a command can name after .env ([0ef29d4](https://github.com/ExaDev/github-runner/commit/0ef29d47a3d3b71af73c04f2d5e8f9687a08ac59)), closes [ExaDev/github-runner#403](https://github.com/ExaDev/github-runner/issues/403)

### Tests

* **cluster:** check the host agent's access on a real k3s ([3cdc334](https://github.com/ExaDev/github-runner/commit/3cdc334563547eb3ab6289340d735546bd603f76)), closes [ExaDev/github-runner#403](https://github.com/ExaDev/github-runner/issues/403)
* **cluster:** list the Leases when the heartbeat read is checked ([46dbcca](https://github.com/ExaDev/github-runner/commit/46dbcca8f4f53c4eef44c51a47cce0b2b2bab6eb)), closes [ExaDev/github-runner#403](https://github.com/ExaDev/github-runner/issues/403)
* **cluster:** wait for the node Lease as the agent does ([69d36ea](https://github.com/ExaDev/github-runner/commit/69d36ea8cae00c1e2f1c2a724e030a0da0d121d5)), closes [ExaDev/github-runner#403](https://github.com/ExaDev/github-runner/issues/403)

## [4.22.0](https://github.com/ExaDev/github-runner/compare/v4.21.0...v4.22.0) (2026-12-30)

### Features

* **cluster:** let the host agent evaluate and write the node's .env ([2d46a88](https://github.com/ExaDev/github-runner/commit/2d46a884a331dc9949e34440a6dfd0ae2dd6a5d5)), closes [ExaDev/github-runner#403](https://github.com/ExaDev/github-runner/issues/403)

### Bug Fixes

* **cluster:** keep a node's image age in the .env the agent writes ([3807273](https://github.com/ExaDev/github-runner/commit/38072737191d7e7893f985ae0ef65b189a420a85)), closes [ExaDev/github-runner#403](https://github.com/ExaDev/github-runner/issues/403)

### Tests

* **cluster:** give the parity playbook a host to lint against ([91e7ffb](https://github.com/ExaDev/github-runner/commit/91e7ffb4541b446a987f7ba5972206dfd0c1277e)), closes [ExaDev/github-runner#403](https://github.com/ExaDev/github-runner/issues/403)
* **cluster:** hold the agent's .env to the one site.yml writes ([4bb4c06](https://github.com/ExaDev/github-runner/commit/4bb4c06f05acb21aebb1355a539792fe230dcb9d)), closes [ExaDev/github-runner#403](https://github.com/ExaDev/github-runner/issues/403)

## [4.21.0](https://github.com/ExaDev/github-runner/compare/v4.20.2...v4.21.0) (2026-12-30)

### Features

* **arc:** grant hosts that apply their state the access an apply needs ([97d5107](https://github.com/ExaDev/github-runner/commit/97d5107c6cee167c18c46c92b2474170dadade97)), closes [ExaDev/github-runner#403](https://github.com/ExaDev/github-runner/issues/403)
* **cluster:** let the host agent apply its files under the regrade Lease ([c9316d5](https://github.com/ExaDev/github-runner/commit/c9316d53dbcbfd66160a9f24da29aeaff1a5820c)), closes [ExaDev/github-runner#403](https://github.com/ExaDev/github-runner/issues/403)

### Bug Fixes

* **cluster:** keep the role and ARC task rules with the host agent steps ([d6e13ab](https://github.com/ExaDev/github-runner/commit/d6e13ab3912a47c032fbfb0b6eaf381b5410cb18)), closes [ExaDev/github-runner#403](https://github.com/ExaDev/github-runner/issues/403)
* **cluster:** stop the host agent for a site.yml run ([9f6eb38](https://github.com/ExaDev/github-runner/commit/9f6eb38160f0ea33bc51686a7879f76bb27d2977)), closes [ExaDev/github-runner#403](https://github.com/ExaDev/github-runner/issues/403)

### Tests

* **cluster:** check the lease protocol on the agent's own Python ([e81e9fa](https://github.com/ExaDev/github-runner/commit/e81e9fa8a37a6d312dafbccc195975647cab1759)), closes [ExaDev/github-runner#403](https://github.com/ExaDev/github-runner/issues/403)
* **cluster:** list the host agent apply switch among the declared defaults ([bdfd7dd](https://github.com/ExaDev/github-runner/commit/bdfd7dd69a613a2b057aa74736e4ac9e7c4b35f1)), closes [ExaDev/github-runner#403](https://github.com/ExaDev/github-runner/issues/403)

## [4.20.2](https://github.com/ExaDev/github-runner/compare/v4.20.1...v4.20.2) (2026-12-30)

### Bug Fixes

* **cluster:** check the agent install before minting its token, and run it in tests ([a67d96f](https://github.com/ExaDev/github-runner/commit/a67d96fe6f015f96d97626a01899d31c5c5dfdaa))
* **cluster:** run the host agent only from what root alone can change ([bb5458f](https://github.com/ExaDev/github-runner/commit/bb5458ff243837a49fda41ab2f13421e35b2acb1)), closes [ExaDev/github-runner#403](https://github.com/ExaDev/github-runner/issues/403)

## [4.20.1](https://github.com/ExaDev/github-runner/compare/v4.20.0...v4.20.1) (2026-12-30)

### Bug Fixes

* **arc:** note a changed release without a handler-style condition ([de1bd04](https://github.com/ExaDev/github-runner/commit/de1bd04edb30621779ac8b3a1264a7f769f60700))

### Performance Improvements

* **arc:** run an autoscaler pass only when a release changed ([7f5c3bb](https://github.com/ExaDev/github-runner/commit/7f5c3bbdcd39723a8fcd31fd202726f505b536c6)), closes [ExaDev/github-runner#434](https://github.com/ExaDev/github-runner/issues/434)

## [4.20.0](https://github.com/ExaDev/github-runner/compare/v4.19.0...v4.20.0) (2026-12-30)

### Features

* **cluster:** add a report-only host agent ([fa20862](https://github.com/ExaDev/github-runner/commit/fa20862e7c4fb2d5c7354fd329ffb0d731193f5e)), closes [ExaDev/github-runner#403](https://github.com/ExaDev/github-runner/issues/403)

### Bug Fixes

* **cluster:** include the host agent install only when the agent is on ([5eff04b](https://github.com/ExaDev/github-runner/commit/5eff04b4859babbeb28031ee2e85f6d6840d675a))
* **cluster:** keep the role tests in step with the extracted task files ([09259da](https://github.com/ExaDev/github-runner/commit/09259daf46a383922372bebf71bf2370f6d9064a))
* **cluster:** list the writable-cgroup parts in the host agent path ([7a263af](https://github.com/ExaDev/github-runner/commit/7a263af4a284cf410228e7a00699d473b6915b90))

### Tests

* **cluster:** drop an ordering the role never promised ([1bd8f11](https://github.com/ExaDev/github-runner/commit/1bd8f116098cc3392b1d853588542b20bc174248))

## [4.19.0](https://github.com/ExaDev/github-runner/compare/v4.18.1...v4.19.0) (2026-12-30)

### Features

* **cluster:** offer the writable-cgroup runtime on containerised nodes ([14caaa3](https://github.com/ExaDev/github-runner/commit/14caaa31bb9105856b5946840d75ebf16d167f16))

### Bug Fixes

* **cluster:** give a node its containerd template through the node-files volume ([2eca584](https://github.com/ExaDev/github-runner/commit/2eca5848babb58586aaf50ecf7ef535cd8bfcd33))
* **cluster:** retry the writable-cgroup API calls and write its template only when on ([a728e12](https://github.com/ExaDev/github-runner/commit/a728e1254d9788fef2d18282c609567dc4588a17))

### Tests

* **cluster:** declare the writable-cgroup default as one both node modes read ([46780f2](https://github.com/ExaDev/github-runner/commit/46780f2735360d5a5284d77db68023a3ea3f46b7))

## [4.18.1](https://github.com/ExaDev/github-runner/compare/v4.18.0...v4.18.1) (2026-12-29)

### Bug Fixes

* **cluster:** hold a server turn's and a resize's Lease per run ([a984b17](https://github.com/ExaDev/github-runner/commit/a984b17a6a2e7909312f78d2bbee81f936dbc191)), closes [ExaDev/github-runner#403](https://github.com/ExaDev/github-runner/issues/403)
* **cluster:** hold the fleet-regrade Lease while a server is taken away ([7353cc8](https://github.com/ExaDev/github-runner/commit/7353cc80cf8379d333b9505ad36b07add073f7b3)), closes [ExaDev/github-runner#403](https://github.com/ExaDev/github-runner/issues/403)
* **cluster:** keep a server turn's Lease only while the server is not as it was ([34bb867](https://github.com/ExaDev/github-runner/commit/34bb86747de61514c14b2f02152cf251a34840f7)), closes [ExaDev/github-runner#403](https://github.com/ExaDev/github-runner/issues/403)
* **cluster:** say how the Lease ends when a server's resize cannot give it back ([e77e886](https://github.com/ExaDev/github-runner/commit/e77e8863870ce3cf44944e1c1e655170bbca427f)), closes [ExaDev/github-runner#403](https://github.com/ExaDev/github-runner/issues/403)

### Tests

* **cluster:** expect a rerun after a stopped demotion to be refused until the Lease is gone ([33c8a9e](https://github.com/ExaDev/github-runner/commit/33c8a9ef4be6dc393860eaa9db49483ee2a7dd2e)), closes [ExaDev/github-runner#403](https://github.com/ExaDev/github-runner/issues/403)
* **cluster:** expect the second Compose read made under the Lease ([4452f2d](https://github.com/ExaDev/github-runner/commit/4452f2d49e171aca10c6fe34dcf2ade3b5c9537e)), closes [ExaDev/github-runner#403](https://github.com/ExaDev/github-runner/issues/403)

## [4.18.0](https://github.com/ExaDev/github-runner/compare/v4.17.0...v4.18.0) (2026-12-29)

### Features

* **arc:** publish each host's desired state and secrets from the reconciler ([5cda0f2](https://github.com/ExaDev/github-runner/commit/5cda0f232960133c07c7869ad6b1e3e351766e0f)), closes [ExaDev/github-runner#403](https://github.com/ExaDev/github-runner/issues/403)

### Bug Fixes

* **arc:** keep the controller pod facts out of host state and require the standby keys ([dc28c8d](https://github.com/ExaDev/github-runner/commit/dc28c8d0e611ef5ce5b9b781f9b5a8d796fb53b2))

### Performance Improvements

* **arc:** remove switched-off features in one call per scale set ([74d706a](https://github.com/ExaDev/github-runner/commit/74d706a433b149b10b06bdc4e08a46bf66bd4042)), closes [ExaDev/github-runner#434](https://github.com/ExaDev/github-runner/issues/434)

### Tests

* **arc:** keep the host state test inventory in its written order ([6937aa2](https://github.com/ExaDev/github-runner/commit/6937aa2a3a3c95aa5b03ccdf86576a1302eceea3))

## [4.17.0](https://github.com/ExaDev/github-runner/compare/v4.16.3...v4.17.0) (2026-12-29)

### Features

* **fleet-alert:** announce a scheduled job that has not succeeded in time ([77415dc](https://github.com/ExaDev/github-runner/commit/77415dc6b6b1b331940fa82740c28c25064a5962))
* **heartbeat:** publish the last success of watched CronJobs ([5088417](https://github.com/ExaDev/github-runner/commit/50884172c083285bbdf85752c4c28e61277aeb17))

## [4.16.3](https://github.com/ExaDev/github-runner/compare/v4.16.2...v4.16.3) (2026-12-28)

### Bug Fixes

* **reconciler:** stop upgrading unchanged releases on every pass ([1a8bd85](https://github.com/ExaDev/github-runner/commit/1a8bd851680acd59a788f05a5834f2a008d0287f)), closes [ExaDev/github-runner#434](https://github.com/ExaDev/github-runner/issues/434)

## [4.16.2](https://github.com/ExaDev/github-runner/compare/v4.16.1...v4.16.2) (2026-12-28)

### Bug Fixes

* **cluster:** bound the watchdog's forced stop of a Colima VM ([69cba4a](https://github.com/ExaDev/github-runner/commit/69cba4a1c69a81e72551f6b42ec9955fe249eaac))
* **cluster:** do not count a dropped guest connection against the mount ([d339b19](https://github.com/ExaDev/github-runner/commit/d339b19484f663718aa3438fb8e3b12c2f95f2fd))
* **cluster:** probe a silent Colima guest without entering the host mount ([35e8306](https://github.com/ExaDev/github-runner/commit/35e83060e9ff873524fac247b721e71d5798191e))
* **cluster:** report a Colima VM whose mount of the home no longer reads ([0c3ee0b](https://github.com/ExaDev/github-runner/commit/0c3ee0baa057527a7a0bea9d3be56b9f3adcc466))

### Tests

* **cluster:** write the mid-probe hold from the guest probe the watchdog runs ([3360b4c](https://github.com/ExaDev/github-runner/commit/3360b4c692e00ff7365020eae0217ebec5ebef26))

## [4.16.1](https://github.com/ExaDev/github-runner/compare/v4.16.0...v4.16.1) (2026-12-28)

### Bug Fixes

* **reconciler:** give back the deploy lock when a pass is stopped ([d04b955](https://github.com/ExaDev/github-runner/commit/d04b9552eaec6c3a32bd3482db0558c1a10704c7))

### Tests

* **mesh:** print the k3s unit when a demoted node still runs it ([ad70a9e](https://github.com/ExaDev/github-runner/commit/ad70a9e85a816ff0c1b7d7691214b2a316944af7)), closes [ExaDev/github-runner#431](https://github.com/ExaDev/github-runner/issues/431)

## [4.16.0](https://github.com/ExaDev/github-runner/compare/v4.15.0...v4.16.0) (2026-12-28)

### Features

* **tart-runner:** admit VMs by idle CPU and memory where asked ([7b02728](https://github.com/ExaDev/github-runner/commit/7b0272868e8714ef7f26a6d82db87021cb151934))

### Tests

* **tart-runner:** give the Linux guest tests a valid admission ([882a18c](https://github.com/ExaDev/github-runner/commit/882a18c549e9468cce6e77dae0772d272bb641db))

## [4.15.0](https://github.com/ExaDev/github-runner/compare/v4.14.0...v4.15.0) (2026-12-27)

### Features

* **autoscaler:** keep a scale set at a minimum while the nodes hold it ([c7cdd5b](https://github.com/ExaDev/github-runner/commit/c7cdd5b0a76196679f0c1ce848525c48f574cf77))

## [4.14.0](https://github.com/ExaDev/github-runner/compare/v4.13.6...v4.14.0) (2026-12-27)

### Features

* **tart-runner:** add the library dependabot-anywhere's Node needs ([45795f6](https://github.com/ExaDev/github-runner/commit/45795f681a997c4f10cf08df18a08e1e087eacc4))
* **tart-runner:** give a Linux guest a tool cache and a compiler ([52a6d0c](https://github.com/ExaDev/github-runner/commit/52a6d0c5c404ea9ebff0c77af25742bfc8613e4b))
* **tart-runner:** run a disposable Linux guest with private ranges refused ([1d9a641](https://github.com/ExaDev/github-runner/commit/1d9a6417b647db30f09613ec16b9deaaeddcce90))

### Bug Fixes

* **tart-runner:** give the Linux image current git from git-core ([817b2fd](https://github.com/ExaDev/github-runner/commit/817b2fdacfa9bd2356e0a95392b103f2861dfc05))
* **tart-runner:** give the Linux image gh from GitHub's archive ([b67c260](https://github.com/ExaDev/github-runner/commit/b67c2609d40b59c781e513fd4adf6cbe869cac8e))
* **tart-runner:** keep updates from restarting the guest under a job ([4396304](https://github.com/ExaDev/github-runner/commit/439630427e835c6116121b2a4c12b3a7328dccdc))
* **tart-runner:** quote the needrestart setting so the guest script runs ([d117ff8](https://github.com/ExaDev/github-runner/commit/d117ff846d15f7fb03198a7fd0d276952641dbfa))
* **tart-runner:** rebuild the template when its build script changes ([b5c8cce](https://github.com/ExaDev/github-runner/commit/b5c8ccece52bde8030fda82045c6163b0631321c))

### Documentation

* **tart-runner:** name the role as the collection ships it ([994a1e7](https://github.com/ExaDev/github-runner/commit/994a1e70e40cde1aaebfb61428c51f2ae69767c9))

## [4.13.6](https://github.com/ExaDev/github-runner/compare/v4.13.5...v4.13.6) (2026-12-27)

### Bug Fixes

* **k8s:** keep the in-cluster credentials while waiting for the API in a pod ([3b59d65](https://github.com/ExaDev/github-runner/commit/3b59d6568b38474ca96a3504dfaee79f588eb03a))

## [4.13.5](https://github.com/ExaDev/github-runner/compare/v4.13.4...v4.13.5) (2026-12-27)

### Continuous Integration

* cap how many mesh scenarios run at once ([bf456f4](https://github.com/ExaDev/github-runner/commit/bf456f4beb43fe40430d11eace4347933a27d847))

## [4.13.4](https://github.com/ExaDev/github-runner/compare/v4.13.3...v4.13.4) (2026-12-27)

### Bug Fixes

* **cluster:** restart a node that came back without its service rules ([83bfe92](https://github.com/ExaDev/github-runner/commit/83bfe923d1e63de87ef1ff34dc1276e765cfc896))

## [4.13.3](https://github.com/ExaDev/github-runner/compare/v4.13.2...v4.13.3) (2026-12-27)

### Bug Fixes

* **bootstrap:** install the one pinned collection list without Galaxy ([63f0b97](https://github.com/ExaDev/github-runner/commit/63f0b979b6b02056a2272815f7d63fc69a1de97c))

## [4.13.2](https://github.com/ExaDev/github-runner/compare/v4.13.1...v4.13.2) (2026-12-27)

### Bug Fixes

* **arc:** survive check mode before a run's namespaces exist ([7807a2b](https://github.com/ExaDev/github-runner/commit/7807a2b85c0889ac9e78456aa334a0a60e5d140c))
* **autoscaler:** bound each per-job record by bytes, newest first ([7f6bc7b](https://github.com/ExaDev/github-runner/commit/7f6bc7b180fe79bc0e3405f1f8e146ce19fe83b0)), closes [#266](https://github.com/ExaDev/github-runner/issues/266)
* **fleet-role:** publish the probe window's summary, not the window ([f351e01](https://github.com/ExaDev/github-runner/commit/f351e0187626fcfeaf71530edad4a967a4f3b97b)), closes [ExaDev/github-runner#266](https://github.com/ExaDev/github-runner/issues/266)

### Tests

* **arc:** keep the API retry working beside the check mode clauses ([e1a376c](https://github.com/ExaDev/github-runner/commit/e1a376cf1ae5e3e95c98b5bb7ddcad854225c235))

## [4.13.1](https://github.com/ExaDev/github-runner/compare/v4.13.0...v4.13.1) (2026-12-26)

### Continuous Integration

* give offline ansible-lint the pinned collections ([54b0383](https://github.com/ExaDev/github-runner/commit/54b038377ea8edf76afa82694f5d43f9c52e3bf0))
* install collections without a live Ansible Galaxy ([4e30421](https://github.com/ExaDev/github-runner/commit/4e30421fa67beccad3e096a33a3671aa9d78575a))

## [4.13.0](https://github.com/ExaDev/github-runner/compare/v4.12.10...v4.13.0) (2026-12-26)

### Features

* **arc:** add an in-cluster reconciler that deploys the ARC half on merge ([1bbf882](https://github.com/ExaDev/github-runner/commit/1bbf882cea354d76e83bbcd619800b1d5971a686)), closes [#338](https://github.com/ExaDev/github-runner/issues/338)
* **arc:** hold a deploy lock while a run changes the cluster ([a85009a](https://github.com/ExaDev/github-runner/commit/a85009a4b31d4e471ea8f6b20b7a4c3f441de8bc)), closes [#338](https://github.com/ExaDev/github-runner/issues/338)

### Bug Fixes

* **arc:** end the lock call when the API rejects a write ([e386b4c](https://github.com/ExaDev/github-runner/commit/e386b4c89acb5c221e4b6fa7bd112b51f4d4e9b0))
* **arc:** say how long the deploy lock's holder may keep it ([83aed02](https://github.com/ExaDev/github-runner/commit/83aed02d705a2d8f0e8b604a914502561fe8c06a))
* **arc:** share the deploy lock between a run's hosts and keep it through API restarts ([69725cb](https://github.com/ExaDev/github-runner/commit/69725cb17ac2ef5f1f46f6c50499af101f42f0d0))
* **arc:** wait for the API again once the deploy lock is held ([4de2d29](https://github.com/ExaDev/github-runner/commit/4de2d295fbb5d929a619c52be5339f04da0f0e39))
* **reconciler:** agree across a cluster's hosts, choose its nodes and skip the client install ([fdf43b9](https://github.com/ExaDev/github-runner/commit/fdf43b9e38ea7266a068e8a142f322f89500484c))
* **reconciler:** build on Alpine 3.24 and pin kubectl to the tested k3s minor ([1e719d0](https://github.com/ExaDev/github-runner/commit/1e719d0221a21d8e2aeea04f89ea7f8cdfdc1c99)), closes [#338](https://github.com/ExaDev/github-runner/issues/338)
* **reconciler:** default to the same release as the other images ([6ef1031](https://github.com/ExaDev/github-runner/commit/6ef10318b23ad181708f2d496774aff38031f063))
* **reconciler:** default to the same release as the other images ([2fe8a43](https://github.com/ExaDev/github-runner/commit/2fe8a43a3a94a54d9560de3e350f4e3697d2ea50))
* **reconciler:** give the pod's user a passwd entry, so ssh can run ([50a6a0b](https://github.com/ExaDev/github-runner/commit/50a6a0bb19c7a3f93fe3f1c1171d8fd886a6dd78))

### Documentation

* **reconciler:** add settings, a first-pass check and the break-glass steps ([f304f15](https://github.com/ExaDev/github-runner/commit/f304f1548f609ba520f401cba283dc207efbf716))

### Tests

* **arc:** make the stand-in kubectl apply one call at a time ([f3ae25b](https://github.com/ExaDev/github-runner/commit/f3ae25b882019d22e8f129086de114ac97e4f56e))
* **arc:** read the voter tolerations check from the locked steps ([a2ed3fc](https://github.com/ExaDev/github-runner/commit/a2ed3fc979d97d415d322455bd97f6dcff1c1acc))
* **arc:** record a stand-in kubectl call once its outcome is settled ([e265564](https://github.com/ExaDev/github-runner/commit/e2655647f0d77719f4ddea0d0390447f342eb375))

## [4.12.10](https://github.com/ExaDev/github-runner/compare/v4.12.9...v4.12.10) (2026-12-26)

### Continuous Integration

* fail and retry the actionlint installer download ([ff49b63](https://github.com/ExaDev/github-runner/commit/ff49b638a8e0a3491bc1e1ea64ff9c7fb56c1de9))

## [4.12.9](https://github.com/ExaDev/github-runner/compare/v4.12.8...v4.12.9) (2026-12-26)

### Bug Fixes

* **arc:** bound the autoscaler reconcile exec so a stuck stream cannot hang the play ([4df7ccd](https://github.com/ExaDev/github-runner/commit/4df7ccd639fee7d6bc4a9d5d03cb861619b1f946))

### Styles

* **arc:** end the reconcile task name with its template ([ee55706](https://github.com/ExaDev/github-runner/commit/ee55706d500376697ab4cf7c736c5734d0737ca5))

## [4.12.8](https://github.com/ExaDev/github-runner/compare/v4.12.7...v4.12.8) (2026-12-26)

### Bug Fixes

* **cluster:** keep a Colima node's images within a host that fills after the run ([4daa24e](https://github.com/ExaDev/github-runner/commit/4daa24e2b5cf9234c7166780504ee4708b43493b)), closes [#248](https://github.com/ExaDev/github-runner/issues/248)
* **cluster:** set the image maximum age on Colima nodes only ([bf2c776](https://github.com/ExaDev/github-runner/commit/bf2c77694f701c7d258639711a28b055638c701c)), closes [#248](https://github.com/ExaDev/github-runner/issues/248)

## [4.12.7](https://github.com/ExaDev/github-runner/compare/v4.12.6...v4.12.7) (2026-12-26)

### Bug Fixes

* **cluster:** keep the node's .env out of verbose output ([a3627b1](https://github.com/ExaDev/github-runner/commit/a3627b19671749fdaca8c6c0c2d17f37c8995721))

## [4.12.6](https://github.com/ExaDev/github-runner/compare/v4.12.5...v4.12.6) (2026-12-25)

### Tests

* **cluster:** refuse a path built from the Colima home that may be empty ([53df1a7](https://github.com/ExaDev/github-runner/commit/53df1a773af92730a1cb9d7e42c9dab1b3f5ddd4))

## [4.12.5](https://github.com/ExaDev/github-runner/compare/v4.12.4...v4.12.5) (2026-12-25)

### Tests

* give the recent-listener heartbeat test a margin under the settle time ([1f98adb](https://github.com/ExaDev/github-runner/commit/1f98adbb00a1f4aad7138e032e2651667e7607eb))
* make the API-wait test refuse two attempts before it answers ([6f180b4](https://github.com/ExaDev/github-runner/commit/6f180b433f7f6095dd69415d50ed64333cd5a555))

## [4.12.4](https://github.com/ExaDev/github-runner/compare/v4.12.3...v4.12.4) (2026-12-25)

### Bug Fixes

* **tart-runner:** remove VMs left under an earlier name prefix ([dccf1f1](https://github.com/ExaDev/github-runner/commit/dccf1f171b14665ef53be8711a6298671170cdb0))

## [4.12.3](https://github.com/ExaDev/github-runner/compare/v4.12.2...v4.12.3) (2026-12-24)

### Build System

* **deps:** replace the unused semantic-release npm plugin with a stub ([1b0265a](https://github.com/ExaDev/github-runner/commit/1b0265a12ed3a035751567a9761e56c05e47821c))

## [4.12.2](https://github.com/ExaDev/github-runner/compare/v4.12.1...v4.12.2) (2026-12-24)

### Bug Fixes

* **deps:** patch cross-spawn and es-toolkit in the release tooling ([f345ef5](https://github.com/ExaDev/github-runner/commit/f345ef5b64bdb31090ef6f8e4a9136b61ee0bcf1))

## [4.12.1](https://github.com/ExaDev/github-runner/compare/v4.12.0...v4.12.1) (2026-12-24)

### Tests

* wait for etcd peer streams before reading the live cluster ([7cf55c6](https://github.com/ExaDev/github-runner/commit/7cf55c60e4da81d7be4991b71160b052d66e9897))

## [4.12.0](https://github.com/ExaDev/github-runner/compare/v4.11.1...v4.12.0) (2026-12-24)

### Features

* **cluster:** let a native node keep CPU out of its allocatable ([0196be4](https://github.com/ExaDev/github-runner/commit/0196be439882de435223cebe382d5a319a7c1218))

## [4.11.1](https://github.com/ExaDev/github-runner/compare/v4.11.0...v4.11.1) (2026-12-24)

### Documentation

* **github-runner-arc:** say how pnpm 10 uses the node cache ([9db825e](https://github.com/ExaDev/github-runner/commit/9db825e834986babe3fba83d7e0400080ed81df0))

## [4.11.0](https://github.com/ExaDev/github-runner/compare/v4.10.0...v4.11.0) (2026-12-24)

### Features

* **cluster:** add a writable-cgroup containerd runtime for native nodes ([9e9bf9a](https://github.com/ExaDev/github-runner/commit/9e9bf9a045529906ee6b1731d3704c6ef9986c7c))

### Bug Fixes

* **cluster:** keep the writable-cgroup label and runtime together ([2ee4a75](https://github.com/ExaDev/github-runner/commit/2ee4a7506eb84dc1b67b836febdb37ca8f0c9ee6))
* **cluster:** set the mode of the containerd template directory ([3eaef10](https://github.com/ExaDev/github-runner/commit/3eaef10ccf4931c559dd95f88cd9428e57471ead))

## [4.10.0](https://github.com/ExaDev/github-runner/compare/v4.9.0...v4.10.0) (2026-12-24)

### Features

* **tart-runner:** admit a new VM only when the host has headroom ([7bd6cda](https://github.com/ExaDev/github-runner/commit/7bd6cdac85a3b78f713b3a9e4035404c914c5afe))

## [4.9.0](https://github.com/ExaDev/github-runner/compare/v4.8.1...v4.9.0) (2026-12-24)

### Features

* **tart-runner:** let a runner carry further labels ([72356e5](https://github.com/ExaDev/github-runner/commit/72356e5def003038728da3a490f3f6e8a4822e98))

## [4.8.1](https://github.com/ExaDev/github-runner/compare/v4.8.0...v4.8.1) (2026-12-24)

### Bug Fixes

* **autoscaler:** count each pooled set at its own request in the ceiling ([1001936](https://github.com/ExaDev/github-runner/commit/10019360b0d4a650fe37a11a5e9408a83f5b5ef4))
* **autoscaler:** keep a quiet set from being raised past a waiting one ([e6a7d83](https://github.com/ExaDev/github-runner/commit/e6a7d8319d150eb6aca94dd615416e5fe40e4abd))
* **autoscaler:** let a fail-safe lower before the slot rule is worked out ([d1f71ba](https://github.com/ExaDev/github-runner/commit/d1f71ba2a901a313bd77f8f081b8942fec4acbb0))

## [4.8.0](https://github.com/ExaDev/github-runner/compare/v4.7.0...v4.8.0) (2026-12-24)

### Features

* **heartbeat:** record and announce runners killed for running out of memory ([6008014](https://github.com/ExaDev/github-runner/commit/6008014c991ca16b21e97e361130d9cc25108a11)), closes [#105](https://github.com/ExaDev/github-runner/issues/105)

### Bug Fixes

* **heartbeat:** end the OOM watcher on a signal or when it stops taking events ([2de15be](https://github.com/ExaDev/github-runner/commit/2de15be7f9b3fce7ceca9949ee72fb1bc1493dac)), closes [#105](https://github.com/ExaDev/github-runner/issues/105)
* **heartbeat:** keep recording OOM kills after the record is emptied ([99dc01e](https://github.com/ExaDev/github-runner/commit/99dc01ea6eceac20374b7bcd2d0abbd15f92e2d7)), closes [#105](https://github.com/ExaDev/github-runner/issues/105)
* **heartbeat:** let the OOM watcher reach the API from its pod ([cad5d13](https://github.com/ExaDev/github-runner/commit/cad5d13d5971a46558a64f86aa7a262f28ed0abf)), closes [#105](https://github.com/ExaDev/github-runner/issues/105)

## [4.7.0](https://github.com/ExaDev/github-runner/compare/v4.6.1...v4.7.0) (2026-12-24)

### Features

* **tart-runner:** run further supervisors on one host and stop only idle ones ([9b9db74](https://github.com/ExaDev/github-runner/commit/9b9db74569c879b1989b0193da197d4fc59cd15a))

## [4.6.1](https://github.com/ExaDev/github-runner/compare/v4.6.0...v4.6.1) (2026-12-23)

### Bug Fixes

* **autoscaler:** leave idle floors out only while something runs ([d08502c](https://github.com/ExaDev/github-runner/commit/d08502c48943de4aa54a91f8fdc76f4a5fdd53ea))
* **autoscaler:** leave idle sets' floor slots out of the ceiling ([afb689a](https://github.com/ExaDev/github-runner/commit/afb689aab9d6d8a4b2f72ed688421bd27b7fb353)), closes [#365](https://github.com/ExaDev/github-runner/issues/365)

## [4.6.0](https://github.com/ExaDev/github-runner/compare/v4.5.1...v4.6.0) (2026-12-23)

### Features

* **tart-runner:** register runners for a whole organisation ([b3cf39c](https://github.com/ExaDev/github-runner/commit/b3cf39cbece3682758695b5002fbd75a4d2c1320)), closes [#317](https://github.com/ExaDev/github-runner/issues/317)

## [4.5.1](https://github.com/ExaDev/github-runner/compare/v4.5.0...v4.5.1) (2026-12-23)

### Bug Fixes

* **cluster:** keep a node's own architecture from running under qemu ([9cd5e56](https://github.com/ExaDev/github-runner/commit/9cd5e561831f3a205c95df840d2bb330e4ca3738))

### Tests

* **cluster:** expect the own-architecture binfmt unit in the role's tests ([1bbd8ab](https://github.com/ExaDev/github-runner/commit/1bbd8abefdaad92aad0ca5cb1e137f0fabf21a88))

## [4.5.0](https://github.com/ExaDev/github-runner/compare/v4.4.0...v4.5.0) (2026-12-23)

### Features

* **role-controller:** keep new pods off a server whose host is overloaded ([5611e2c](https://github.com/ExaDev/github-runner/commit/5611e2c4ea92531d625b0b9d437c8da37867eb44))

### Bug Fixes

* **arc:** do not refuse a privileged profile over a voter's passing condition ([f3f3344](https://github.com/ExaDev/github-runner/commit/f3f33440ac6d47e4a022db4bb7912be4b29a8e01))
* **cluster:** finish a removed server that has no way to the API ([af2ebc5](https://github.com/ExaDev/github-runner/commit/af2ebc57ec9a93daca14c4d65bca20351557f050)), closes [#288](https://github.com/ExaDev/github-runner/issues/288)
* **role-controller:** keep the probe's window when its first publish fails ([5d6ac68](https://github.com/ExaDev/github-runner/commit/5d6ac6893012fade89f799bc1b13995beb06e809))
* **role-controller:** set and lift the vote-only taint and its note in one patch ([3ee3b16](https://github.com/ExaDev/github-runner/commit/3ee3b16ead6bb21411c9bbf71902e4f850dfdaa4))
* **secrets-onepassword:** read the item with bash ([ffbc6ed](https://github.com/ExaDev/github-runner/commit/ffbc6ed72b4d9ee546c0f022c224fb24853fee48))

### Tests

* **mesh:** wait for the status to report a held server ([e840835](https://github.com/ExaDev/github-runner/commit/e840835955e7273a9f3c4f6ca36dfd20a1ea5c11))
* **node-cache-pruner:** run the script in the C locale ([c2a1ae2](https://github.com/ExaDev/github-runner/commit/c2a1ae208b6d506cb81d2f97c70cb16204ab11a4))

## [4.4.0](https://github.com/ExaDev/github-runner/compare/v4.3.2...v4.4.0) (2026-12-22)

### Features

* **cluster:** let a Compose node set its kubelet image GC and eviction figures ([fbc3a78](https://github.com/ExaDev/github-runner/commit/fbc3a78127bbaca78c59af470d804bc475789583))

## [4.3.2](https://github.com/ExaDev/github-runner/compare/v4.3.1...v4.3.2) (2026-12-22)

### Bug Fixes

* **cluster:** have the watchdog start a stopped Colima VM and report a missing address ([98f5d7e](https://github.com/ExaDev/github-runner/commit/98f5d7eb468f72702ae56f6fca8fc3cdc3117444))

## [4.3.1](https://github.com/ExaDev/github-runner/compare/v4.3.0...v4.3.1) (2026-12-22)

### Bug Fixes

* **cluster:** end a killed VM's leftover network bridge before a Colima profile starts ([f454b42](https://github.com/ExaDev/github-runner/commit/f454b420ece1d5e16bcadffbf5fc9d773b5c50f5))

## [4.3.0](https://github.com/ExaDev/github-runner/compare/v4.2.1...v4.3.0) (2026-12-22)

### Features

* compare etcd's commit latency under a trim timer and online discard ([7d55bf7](https://github.com/ExaDev/github-runner/commit/7d55bf76d500e6ad5ec2e7ba29da29fffa41a129))

### Bug Fixes

* **cluster:** enable a VM timer that runs unenabled and load units left stale ([1baf88e](https://github.com/ExaDev/github-runner/commit/1baf88e1befc9eb67c282d70b470d58ec32684ef))
* **cluster:** find the data disk on a host with Colima's default home ([d3b7448](https://github.com/ExaDev/github-runner/commit/d3b7448380a06809a81cd30e1376ecf455c0b216))
* **cluster:** give each voter's trim its own slot and prove it returns blocks ([5b8b9b2](https://github.com/ExaDev/github-runner/commit/5b8b9b2ff435b7a5f40c8608e6264fb9c080d1ba))
* **cluster:** read the applied storage ceiling without a back-reference ([d4cba84](https://github.com/ExaDev/github-runner/commit/d4cba840e18677fcd28f0194aace408c97587cba))
* put the voter's state back whatever stops the trim measurement ([4612c75](https://github.com/ExaDev/github-runner/commit/4612c75d60a7210aaefed61e39c3572bbf4269dd))

## [4.2.1](https://github.com/ExaDev/github-runner/compare/v4.2.0...v4.2.1) (2026-12-22)

### Bug Fixes

* **cluster:** keep the user's Docker context when the role stops a Colima VM ([a678849](https://github.com/ExaDev/github-runner/commit/a678849af7819b1223373a658c49e4acf0310e33))

## [4.2.0](https://github.com/ExaDev/github-runner/compare/v4.1.1...v4.2.0) (2026-12-22)

### Features

* **role-controller:** report the path into each voter from the other nodes ([51904f6](https://github.com/ExaDev/github-runner/commit/51904f6e0db398788d08d6a8ae805d6b761e6205))

## [4.1.1](https://github.com/ExaDev/github-runner/compare/v4.1.0...v4.1.1) (2026-12-22)

### Bug Fixes

* **cluster:** start the Colima VM outside launchd's background tier ([503bc21](https://github.com/ExaDev/github-runner/commit/503bc2139ba097227cfe9d536e8c521f1aea86be))

## [4.1.0](https://github.com/ExaDev/github-runner/compare/v4.0.3...v4.1.0) (2026-12-22)

### Features

* **arc:** let pooled profiles tolerate taints per profile ([70bd2ef](https://github.com/ExaDev/github-runner/commit/70bd2ef71a44bbe159308071440ccdbe057d13ac))
* **cluster:** reserve a server's k3s memory out of allocatable ([f6b44a2](https://github.com/ExaDev/github-runner/commit/f6b44a2b64c90d4ce6f24209faa8ec01382bbdf4))

## [4.0.3](https://github.com/ExaDev/github-runner/compare/v4.0.2...v4.0.3) (2026-12-22)

### Bug Fixes

* **role-controller:** count a voter cut off across a membership change ([9be41ff](https://github.com/ExaDev/github-runner/commit/9be41ffc3981694d222c09835b75316de5e4e2e1))
* size the Colima VM beside a Tart runner and swap out a voter its peers cannot reach ([b7198ee](https://github.com/ExaDev/github-runner/commit/b7198eeb759604be87ae6aa6d4f36e0edc36b841))

## [4.0.2](https://github.com/ExaDev/github-runner/compare/v4.0.1...v4.0.2) (2026-12-22)

### Bug Fixes

* **runner-image:** carry xz like GitHub's ubuntu image ([91cb9b1](https://github.com/ExaDev/github-runner/commit/91cb9b1d3ba7ba474d9a69e1b4df62049694a691))

## [4.0.1](https://github.com/ExaDev/github-runner/compare/v4.0.0...v4.0.1) (2026-12-22)

### Bug Fixes

* **role-controller:** probe the k3s supervisor port, not etcd's peer port ([1707d6e](https://github.com/ExaDev/github-runner/commit/1707d6ef8be143f3878a536e425c80b0ea3fdd26))

## [4.0.0](https://github.com/ExaDev/github-runner/compare/v3.22.4...v4.0.0) (2026-12-22)

### ⚠ BREAKING CHANGES

* **cluster:** github_runner_cluster_tailscale_api_token, the
1Password field tailscale-api-token and bootstrap.sh's
TAILSCALE_API_TOKEN are no longer read. Set
github_runner_cluster_tailscale_oauth_client_secret (1Password field
tailscale-oauth-client-secret, bootstrap.sh TAILSCALE_OAUTH_CLIENT_SECRET)
to the secret of an OAuth client with the policy_file and auth_keys
scopes that owns github_runner_cluster_mesh_tag.

### Features

* **cluster:** mint the Tailscale API token from an OAuth client ([4ca484c](https://github.com/ExaDev/github-runner/commit/4ca484c70eec2b6a17fcba1c925cf9c490ae1e6b)), closes [#316](https://github.com/ExaDev/github-runner/issues/316)

## [3.22.4](https://github.com/ExaDev/github-runner/compare/v3.22.3...v3.22.4) (2026-12-22)

### Bug Fixes

* **autoscaler:** raise a saturated set when the floors alone reach the ceiling ([c5cf2d1](https://github.com/ExaDev/github-runner/commit/c5cf2d15381305fed105ede6b8b2271b569433ca))

## [3.22.3](https://github.com/ExaDev/github-runner/compare/v3.22.2...v3.22.3) (2026-12-22)

### Bug Fixes

* **cluster:** keep a voter's k3s off the host's virtiofs share ([5609cdd](https://github.com/ExaDev/github-runner/commit/5609cdd4f022d98e72be6d8ca53d8f3909d56b2d))
* **cluster:** pass node-volume.sh put's content in the environment ([6276144](https://github.com/ExaDev/github-runner/commit/6276144af6e83a30ee63fcd8b79eadf86fe76d06))
* **cluster:** skip the static pod volume cleanup on a native node ([5d7ada4](https://github.com/ExaDev/github-runner/commit/5d7ada45e195afd7f9c5fffc377a0b6b59e29b88))

### Tests

* **mesh:** read the role directory from the fleet-role volume ([75e3497](https://github.com/ExaDev/github-runner/commit/75e349775acacf8de4dbd7a2f6be07643abc8124))

## [3.22.2](https://github.com/ExaDev/github-runner/compare/v3.22.1...v3.22.2) (2026-12-22)

### Bug Fixes

* **cluster:** read Colima VM state without the colima CLI ([4dac815](https://github.com/ExaDev/github-runner/commit/4dac815341a689aa86600449fde380fb9f3b76e1))

## [3.22.1](https://github.com/ExaDev/github-runner/compare/v3.22.0...v3.22.1) (2026-12-22)

### Bug Fixes

* **arc:** keep a scope's runner pods apart across its scale sets ([48cd9de](https://github.com/ExaDev/github-runner/commit/48cd9ded76d9c7cfbd05b9e50993a80ba1271b90))
* **cluster:** bound a Colima node's image storage by the host's free space ([55c36c4](https://github.com/ExaDev/github-runner/commit/55c36c41b7eea9e00b0abec0eab61024c5d6aceb))
* **fleet-role:** count only current members as a voter's connected peers ([0979de3](https://github.com/ExaDev/github-runner/commit/0979de31fc3233177a7c4b425c8a02f111d9ac6f)), closes [#259](https://github.com/ExaDev/github-runner/issues/259)
* **github_runner_arc:** end the spread task's name with its template ([6ad0514](https://github.com/ExaDev/github-runner/commit/6ad0514d6f8667aba7bf8ef012f9c974181f1568))

### Styles

* **arc:** end the spread task's name on one template ([5dc9e70](https://github.com/ExaDev/github-runner/commit/5dc9e7018109ef99a9a24123785200898d92cf83))

## [3.22.0](https://github.com/ExaDev/github-runner/compare/v3.21.0...v3.22.0) (2026-12-22)

### Features

* **arc:** keep the role's own node taints through the API ([77fc74f](https://github.com/ExaDev/github-runner/commit/77fc74fdcbab2b7a57c4d06414bec5232ebf40bf))

### Bug Fixes

* **github_runner_arc:** end each taint task's name with its phase ([6e7f617](https://github.com/ExaDev/github-runner/commit/6e7f617aab2026aefd13ec0f15003813877822b1))

### Documentation

* **arc:** document nodes kept for chosen profiles only ([05cabe2](https://github.com/ExaDev/github-runner/commit/05cabe2e33bcb78c271b33337e6b2e0c164de2c7))

### Tests

* **arc:** guard the role's own node taints ([25eec26](https://github.com/ExaDev/github-runner/commit/25eec2606f95dcb4b9c6745c25ad9c1c8ee34b86))
* **arc:** read the pressure reporter's DaemonSet among templated definitions ([f29cd80](https://github.com/ExaDev/github-runner/commit/f29cd80287c4633c5cf47c196762006c3230a45f))

## [3.21.0](https://github.com/ExaDev/github-runner/compare/v3.20.2...v3.21.0) (2026-12-22)

### Features

* **cluster:** keep CPU for a Compose server's k3s ahead of its pods ([b9c3a84](https://github.com/ExaDev/github-runner/commit/b9c3a84b8504b43ec8d758203ff78bd58b1e40f3)), closes [#328](https://github.com/ExaDev/github-runner/issues/328)

### Bug Fixes

* **cluster:** start a server without a CPU weight as before ([656ed5b](https://github.com/ExaDev/github-runner/commit/656ed5bf23cfd3fc64263883702d395875f22db3))

### Tests

* **cluster:** let the main argument spec declare the two Compose CPU variables ([17cf5b3](https://github.com/ExaDev/github-runner/commit/17cf5b3bf66d4930866e02cbc452d66a3f549890))

## [3.20.2](https://github.com/ExaDev/github-runner/compare/v3.20.1...v3.20.2) (2026-12-22)

### Bug Fixes

* **github_runner_cluster:** refuse to take a voter away while another server has only just started ([d31b31a](https://github.com/ExaDev/github-runner/commit/d31b31ad0fe761dfb1f3cc40bd764c401cadbbaf))

### Tests

* give the role's tests what the stability check reads ([762524a](https://github.com/ExaDev/github-runner/commit/762524abee2aa79c6358ebd76caffa37b4cf0331))
* **mesh:** run the scenarios with a short stability window and check the default refuses ([f9083ce](https://github.com/ExaDev/github-runner/commit/f9083ce037402d50e6873a9a8787fbd6d4507972))

## [3.20.1](https://github.com/ExaDev/github-runner/compare/v3.20.0...v3.20.1) (2026-12-21)

### Bug Fixes

* retry transient API failures in every single-object kubernetes.core task ([14e2ff5](https://github.com/ExaDev/github-runner/commit/14e2ff57907d44d9138eb752e68212873ec0274e))

### Tests

* require the transient retry on every API call of the ARC and cluster roles ([894610b](https://github.com/ExaDev/github-runner/commit/894610bf916464b1f750d99b4dcfa6ade204aced))

## [3.20.0](https://github.com/ExaDev/github-runner/compare/v3.19.0...v3.20.0) (2026-12-21)

### Features

* **autoscaler:** work the memory budget out from the eligible nodes ([4dfcd99](https://github.com/ExaDev/github-runner/commit/4dfcd9939bf4a8e5ca00a64e508bffc17723a463))

## [3.19.0](https://github.com/ExaDev/github-runner/compare/v3.18.0...v3.19.0) (2026-12-21)

### Features

* **arc:** set a runner container environment default on every scale set ([8061ea0](https://github.com/ExaDev/github-runner/commit/8061ea00efe7bbb430e48f95799d5bb0b31e3bb9))

### Bug Fixes

* **arc:** create every ConfigMap the runner pods mount from one list ([64a2a11](https://github.com/ExaDev/github-runner/commit/64a2a11766ee57fcd795389378c57fd0fe0ba67f))
* **arc:** require a Node preload instead of setting the autoselection flag ([4c35dfb](https://github.com/ExaDev/github-runner/commit/4c35dfb30dcce79d00141faa8a2264f56e96e4d1))
* retry a refused connection as until sees it on ansible-core 2.19+ ([43ab105](https://github.com/ExaDev/github-runner/commit/43ab105dbb45c7a9bc0f9426e85413bf41b9ff6a))
* ride out a restart of the k3s server a run talks to ([9daeb5d](https://github.com/ExaDev/github-runner/commit/9daeb5d01c996d30460c31e6d64b1be0b5948a99))

## [3.18.0](https://github.com/ExaDev/github-runner/compare/v3.17.3...v3.18.0) (2026-12-21)

### Features

* **cluster:** keep a Mac's VM processes ahead of its other work for CPU ([0278362](https://github.com/ExaDev/github-runner/commit/0278362e87d46644088fe42e61a33800c571d0ce))

### Bug Fixes

* **cluster:** answer AAAA for external names with no records on an IPv4-only cluster ([5c53357](https://github.com/ExaDev/github-runner/commit/5c53357877a309aec49083e189f0faab94571ae0))
* **cluster:** read the cluster DNS from the target and move pods off voters ([e528ad3](https://github.com/ExaDev/github-runner/commit/e528ad3ec49108641f77ba8236992a97df154612))

### Tests

* **cluster:** bound the forced-voter case by its deletions, not its last message ([1378d31](https://github.com/ExaDev/github-runner/commit/1378d3119f8b7e3ddbf392a0de8707fa12feb824))
* **cluster:** check each forced move deleted the pod the schedule put on m3 ([9973788](https://github.com/ExaDev/github-runner/commit/9973788a669c8e49c42e34e374d9dd7a8779534b))
* **cluster:** narrow the system-domain check to the profile's own job ([9ad9ced](https://github.com/ExaDev/github-runner/commit/9ad9ced7ff2627f68fd529f16104dd4a503da65e))
* **cluster:** resolve names through k3s's CoreDNS after the role's DNS tasks ([fa2ab6d](https://github.com/ExaDev/github-runner/commit/fa2ab6d452e47de563d36a110e05a87b2c6e45e7))

## [3.17.3](https://github.com/ExaDev/github-runner/compare/v3.17.2...v3.17.3) (2026-12-21)

### Bug Fixes

* **autoscaler:** leave an unreadable pooled scale set out instead of stopping the poll ([4454213](https://github.com/ExaDev/github-runner/commit/44542133f360a308b83415f876a023d7b62f517e))

## [3.17.2](https://github.com/ExaDev/github-runner/compare/v3.17.1...v3.17.2) (2026-12-21)

### Bug Fixes

* **github_runner_cluster:** publish the kubeconfig atomically for host readers ([0324abb](https://github.com/ExaDev/github-runner/commit/0324abbb6bebb6e469066a72eb725ecf38d019d5))

## [3.17.1](https://github.com/ExaDev/github-runner/compare/v3.17.0...v3.17.1) (2026-12-20)

### Bug Fixes

* **regrade:** bound the level probe by the sample interval alone ([039c738](https://github.com/ExaDev/github-runner/commit/039c7388845934a47ca50e389aedec0596803880))
* **regrade:** keep sampling when docker cannot be asked for the level ([f85eb7b](https://github.com/ExaDev/github-runner/commit/f85eb7bd83784945acbb9148051f41cb0c6a0b8e))
* **regrade:** read the level probe's bound when probing, not when sourced ([0fe38f8](https://github.com/ExaDev/github-runner/commit/0fe38f8006b80c44bcbe45f40ad1d92539a7fb15))
* **regrade:** stop a probe's whole tree, by SIGKILL if SIGTERM is ignored ([a7b1387](https://github.com/ExaDev/github-runner/commit/a7b138714871c0ab75f3851bbf67ed5fe730daf4))

## [3.17.0](https://github.com/ExaDev/github-runner/compare/v3.16.4...v3.17.0) (2026-12-20)

### Features

* **arc:** remove the eligibility label from nodes taken off the eligible set ([47d5537](https://github.com/ExaDev/github-runner/commit/47d5537df7442432d9338062105376721c2a4e50)), closes [#252](https://github.com/ExaDev/github-runner/issues/252)

### Bug Fixes

* **cluster:** spread cluster DNS off the etcd voters and bound node container logs ([266ab59](https://github.com/ExaDev/github-runner/commit/266ab59dc7416422bab96ea52ff35d7b1431d840)), closes [#252](https://github.com/ExaDev/github-runner/issues/252)

## [3.16.4](https://github.com/ExaDev/github-runner/compare/v3.16.3...v3.16.4) (2026-12-18)

### Bug Fixes

* **tart-runner:** read the App key over ssh when an op ssh host is set ([abe8e23](https://github.com/ExaDev/github-runner/commit/abe8e236f6023aae377858878f521e78a7aeda1a))

## [3.16.3](https://github.com/ExaDev/github-runner/compare/v3.16.2...v3.16.3) (2026-12-18)

### Bug Fixes

* **tart-runner:** keep the VM's standard input open while the runner runs ([dcbe6d9](https://github.com/ExaDev/github-runner/commit/dcbe6d9c11cbfeb241d1a675ad39dfb26038ac0d))

## [3.16.2](https://github.com/ExaDev/github-runner/compare/v3.16.1...v3.16.2) (2026-12-16)

### Bug Fixes

* **arc:** list a departed namespace's releases with explicit state flags ([aba56c4](https://github.com/ExaDev/github-runner/commit/aba56c4232bd402fc88ba4682a9f1481fb426718))

## [3.16.1](https://github.com/ExaDev/github-runner/compare/v3.16.0...v3.16.1) (2026-12-12)

### Bug Fixes

* **macos:** give each Tart host its own runner prefix and deregister stale runners ([79c3b65](https://github.com/ExaDev/github-runner/commit/79c3b652f843dd7350eda85e39ae30aa1b4dec25))

## [3.16.0](https://github.com/ExaDev/github-runner/compare/v3.15.11...v3.16.0) (2026-12-12)

### Features

* **macos:** install a job's toolchain into the Tart template and rebuild it when its inputs change ([ac41c70](https://github.com/ExaDev/github-runner/commit/ac41c703af8cd27d3ad396faec785d0b3f68263c))

## [3.15.11](https://github.com/ExaDev/github-runner/compare/v3.15.10...v3.15.11) (2026-12-12)

### Bug Fixes

* **macos:** retry the Tart supervisor start while launchd removes the old agent ([2f28a66](https://github.com/ExaDev/github-runner/commit/2f28a66eb0ec21242315beb812c707aa84188b7c))

## [3.15.10](https://github.com/ExaDev/github-runner/compare/v3.15.9...v3.15.10) (2026-12-12)

### Bug Fixes

* **macos:** register Tart runners with the platform labels ([795785a](https://github.com/ExaDev/github-runner/commit/795785afd3d68944df7d6683b2a1446ad30d1617))

### Documentation

* **macos:** say what the Tart role needs first, what success looks like and how its labels coexist ([a113268](https://github.com/ExaDev/github-runner/commit/a1132682879dee761a633871c431071532af294f))

## [3.15.9](https://github.com/ExaDev/github-runner/compare/v3.15.8...v3.15.9) (2026-12-12)

### Bug Fixes

* **macos:** remove a stale throwaway VM before building the Tart template ([7a68cd4](https://github.com/ExaDev/github-runner/commit/7a68cd499665bcd3940fedd14eaca14d9fd64e89))

## [3.15.8](https://github.com/ExaDev/github-runner/compare/v3.15.7...v3.15.8) (2026-12-12)

### Bug Fixes

* **macos:** turn remote login off in the template through launchctl ([26a5076](https://github.com/ExaDev/github-runner/commit/26a507675a811f1ab286b4794e2bca4114ca9107))

## [3.15.7](https://github.com/ExaDev/github-runner/compare/v3.15.6...v3.15.7) (2026-12-12)

### Bug Fixes

* **macos:** poll the Tart template build instead of holding one connection for it ([800741a](https://github.com/ExaDev/github-runner/commit/800741af7887dc74ce0ac64327773418e96e3f5d))

## [3.15.6](https://github.com/ExaDev/github-runner/compare/v3.15.5...v3.15.6) (2026-12-12)

### Bug Fixes

* **macos:** run the Tart supervisor in the connecting user's login session ([6a8b45d](https://github.com/ExaDev/github-runner/commit/6a8b45d54566f50e2d55073fd33df182350869bd))

### Tests

* **macos:** make the fake guest agent answer only once the VM has started ([2e97910](https://github.com/ExaDev/github-runner/commit/2e97910b9137dcb7dfb1a9abf534b23636705ee8))

## [3.15.5](https://github.com/ExaDev/github-runner/compare/v3.15.4...v3.15.5) (2026-12-12)

### Bug Fixes

* **macos:** trust the Tart tap and make the programs' parent directory traversable ([f5d3d3f](https://github.com/ExaDev/github-runner/commit/f5d3d3fd94aef4bceada1e94f222e5eb3f932a48))

## [3.15.4](https://github.com/ExaDev/github-runner/compare/v3.15.3...v3.15.4) (2026-12-12)

### Bug Fixes

* **macos:** tap the Tart repository and let the supervisor account run its programs ([4a9ea2d](https://github.com/ExaDev/github-runner/commit/4a9ea2d67e088cd78e49971bb07e00181e576ec2))

## [3.15.3](https://github.com/ExaDev/github-runner/compare/v3.15.2...v3.15.3) (2026-12-12)

### Bug Fixes

* **macos:** take a free account UID for the Tart runner and stop when the account is not created ([c052785](https://github.com/ExaDev/github-runner/commit/c0527850ec77626a970b39e6579b23b5585fccd1))

## [3.15.2](https://github.com/ExaDev/github-runner/compare/v3.15.1...v3.15.2) (2026-12-12)

### Bug Fixes

* **macos:** update the Command Line Tools when Homebrew refuses to install Tart ([cd9a59e](https://github.com/ExaDev/github-runner/commit/cd9a59ef1ea22d43330cff05efa0e57dba2f4435))

## [3.15.1](https://github.com/ExaDev/github-runner/compare/v3.15.0...v3.15.1) (2026-12-12)

### Tests

* **macos:** add a dispatch workflow that shows a job runs in a Tart VM ([c2e396c](https://github.com/ExaDev/github-runner/commit/c2e396c502618f651338b70a2d9eefc60960da62))

### Continuous Integration

* **macos:** let actionlint accept the Tart VM runner label ([91d4479](https://github.com/ExaDev/github-runner/commit/91d4479cab7b1d5888f6dbf75168666a703cc387))

## [3.15.0](https://github.com/ExaDev/github-runner/compare/v3.14.0...v3.15.0) (2026-12-12)

### Features

* **macos:** run one disposable Tart VM per job on an Apple Silicon host ([35e83e3](https://github.com/ExaDev/github-runner/commit/35e83e32090ba94ca1a4376b0c43fa7eef942b3c))

### Documentation

* **macos:** say who the Tart runner role is for, how to enable it and where to get help ([30d4095](https://github.com/ExaDev/github-runner/commit/30d40959297c305fb56705d9a1e7cb8fbf0c9144))

## [3.14.0](https://github.com/ExaDev/github-runner/compare/v3.13.0...v3.14.0) (2026-12-09)

### Features

* **image:** install the Obsidian app's Electron runtime packages in the runner images ([e53e805](https://github.com/ExaDev/github-runner/commit/e53e805da01bdca58a6c25742a03369d73ef3491))

## [3.13.0](https://github.com/ExaDev/github-runner/compare/v3.12.1...v3.13.0) (2026-12-08)

### Features

* **tool-images:** carry Rust 1.100.1 in the Rust tool image ([7430ebd](https://github.com/ExaDev/github-runner/commit/7430ebdb8e099a6c398f8faac296026d5ba658b3))

## [3.12.1](https://github.com/ExaDev/github-runner/compare/v3.12.0...v3.12.1) (2026-12-05)

### Bug Fixes

* **cluster:** read the link reading from the reader's last line ([681fed7](https://github.com/ExaDev/github-runner/commit/681fed72f8dcad0cd4999d1422725bd517a907b3))

## [3.12.0](https://github.com/ExaDev/github-runner/compare/v3.11.1...v3.12.0) (2026-12-05)

### Features

* **cluster:** let a consumer enable NetworkPolicy enforcement ([cc9b39f](https://github.com/ExaDev/github-runner/commit/cc9b39f732aead7c6d62aee1f9cbfa6b6a30cd22)), closes [#289](https://github.com/ExaDev/github-runner/issues/289)

## [3.11.1](https://github.com/ExaDev/github-runner/compare/v3.11.0...v3.11.1) (2026-12-01)

### Bug Fixes

* **arc:** keep the platform Deployments on the eligible nodes ([8baba80](https://github.com/ExaDev/github-runner/commit/8baba802173b0c9bcbe0a2eb7038409dc11b3f1b))

## [3.11.0](https://github.com/ExaDev/github-runner/compare/v3.10.0...v3.11.0) (2026-11-28)

### Features

* **build-image:** carry zstd, gh and Chromium's system packages ([3ab4033](https://github.com/ExaDev/github-runner/commit/3ab4033ad7700f3a46ac2648046c77fe3c935b19))

## [3.10.0](https://github.com/ExaDev/github-runner/compare/v3.9.2...v3.10.0) (2026-11-28)

### Features

* **image:** install zstd and Chromium's system packages in the runner image ([adf9816](https://github.com/ExaDev/github-runner/commit/adf981615eced65690aede9c24879663db08d4ee))

### Tests

* **image:** check the runner image carries zstd, gh, yq and Chromium's system packages ([ec28848](https://github.com/ExaDev/github-runner/commit/ec288482849a6a40a03d7857e7b33750876fdbcb))
* **image:** skip the musl Node.js builds when picking the runner's Node.js ([7e860ed](https://github.com/ExaDev/github-runner/commit/7e860ed8daf46c5bbd9cbe1d793f89ab34800289))

## [3.9.2](https://github.com/ExaDev/github-runner/compare/v3.9.1...v3.9.2) (2026-11-27)

### Bug Fixes

* **secrets:** ship the 1Password forwarder inside the role ([3c92fa2](https://github.com/ExaDev/github-runner/commit/3c92fa22567ab9b953a0dee053e9e2aa926e2987))

## [3.9.1](https://github.com/ExaDev/github-runner/compare/v3.9.0...v3.9.1) (2026-11-27)

### Documentation

* say workflows must not rely on tools only this image has ([4b9bf8b](https://github.com/ExaDev/github-runner/commit/4b9bf8bd29d4ca8918a585ae6580e2a63b63eb36))

## [3.9.0](https://github.com/ExaDev/github-runner/compare/v3.8.0...v3.9.0) (2026-11-27)

### Features

* **secrets:** read 1Password on another machine, or with a service account ([3015bc2](https://github.com/ExaDev/github-runner/commit/3015bc2c13c738373152be8dd5a0b25f3fb3851b))

### Bug Fixes

* **secrets:** pass OP_ACCOUNT to the remote op ([e51decd](https://github.com/ExaDev/github-runner/commit/e51decd3e49958fe2233d226e6d4e605668c3930))

## [3.8.0](https://github.com/ExaDev/github-runner/compare/v3.7.3...v3.8.0) (2026-11-27)

### Features

* **image:** install yq, as GitHub's ubuntu-24.04 image does ([d67f905](https://github.com/ExaDev/github-runner/commit/d67f905095fdbd52f7519eada6bac782b756be14))

## [3.7.3](https://github.com/ExaDev/github-runner/compare/v3.7.2...v3.7.3) (2026-11-26)

### Continuous Integration

* deal unit test shards by measured module durations ([6efce14](https://github.com/ExaDev/github-runner/commit/6efce14b8677f02c1f9741d310dca21d72e2fcc3)), closes [#277](https://github.com/ExaDev/github-runner/issues/277)

## [3.7.2](https://github.com/ExaDev/github-runner/compare/v3.7.1...v3.7.2) (2026-11-26)

### Continuous Integration

* raise the unit test timeout above the heaviest shard ([e88c747](https://github.com/ExaDev/github-runner/commit/e88c7472ce46d67481959f8fbe3eb3a66d21c42c))

### Miscellaneous Chores

* **deps-dev:** update vulnerable release tooling dependencies ([34cfa02](https://github.com/ExaDev/github-runner/commit/34cfa02e2e41d827a43d418e5119bb727a921076))

## [3.7.1](https://github.com/ExaDev/github-runner/compare/v3.7.0...v3.7.1) (2026-11-26)

### Continuous Integration

* split the runtime autostart tests so shards can share them ([046ef9d](https://github.com/ExaDev/github-runner/commit/046ef9d5f61a6d0a4a8029fbae62f5b220b6da16))

## [3.7.0](https://github.com/ExaDev/github-runner/compare/v3.6.2...v3.7.0) (2026-11-26)

### Features

* **tool-images:** add a Rust tool image with cross-compilation tools ([04418fe](https://github.com/ExaDev/github-runner/commit/04418fed25f335511c0cb057435160791edcd276)), closes [#273](https://github.com/ExaDev/github-runner/issues/273)

## [3.6.2](https://github.com/ExaDev/github-runner/compare/v3.6.1...v3.6.2) (2026-11-26)

### Bug Fixes

* **cluster:** run 32-bit x86 programs natively in an x86_64 Colima VM ([1840071](https://github.com/ExaDev/github-runner/commit/18400711e48cf45083d4ebf657e175086195fd63))

## [3.6.1](https://github.com/ExaDev/github-runner/compare/v3.6.0...v3.6.1) (2026-11-19)

### Bug Fixes

* **arc:** let an unreadable listener list fail the heartbeat instead of reading as no listener ([0c5499b](https://github.com/ExaDev/github-runner/commit/0c5499bb75d1d21d63ba99f867141df6dc228f6c))
* **arc:** withhold the heartbeat until a scale set's listener has settled ([52357e0](https://github.com/ExaDev/github-runner/commit/52357e0283fa185f0abf4d58daa23541aaf8816d))

## [3.6.0](https://github.com/ExaDev/github-runner/compare/v3.5.0...v3.6.0) (2026-11-17)

### Features

* **arc:** give the listener container resources ([1b11740](https://github.com/ExaDev/github-runner/commit/1b11740905303c2039c73dce4743d5587e70c7b7)), closes [#261](https://github.com/ExaDev/github-runner/issues/261)

## [3.5.0](https://github.com/ExaDev/github-runner/compare/v3.4.0...v3.5.0) (2026-11-17)

### Features

* **tool-images:** add a static strace tool-cache image ([b1740b5](https://github.com/ExaDev/github-runner/commit/b1740b550392b71bcdec3ca4f4369f244c705af2))

## [3.4.0](https://github.com/ExaDev/github-runner/compare/v3.3.0...v3.4.0) (2026-11-17)

### Features

* **cluster:** restart a Colima VM whose runtime stops answering between runs ([d99991d](https://github.com/ExaDev/github-runner/commit/d99991d9e74b30a6220e97490d09810a3f18de0e))

## [3.3.0](https://github.com/ExaDev/github-runner/compare/v3.2.2...v3.3.0) (2026-11-16)

### Features

* **cluster:** move etcd's peer traffic onto the servers' LAN addresses ([ac906ff](https://github.com/ExaDev/github-runner/commit/ac906ff637e73957fdf975c9f1290ccf72db2605))

### Bug Fixes

* **cluster:** check the etcd LAN address against the host's LAN addresses ([f53461e](https://github.com/ExaDev/github-runner/commit/f53461e32a33c60715cfbbf19a760f61b5f47c3c))
* **role-controller:** probe each voter at its etcd member's address ([1bf6a1b](https://github.com/ExaDev/github-runner/commit/1bf6a1b0d29138248204569b5e8c8350e17693c2))
* **test:** give each run's writer names of its own ([d7dface](https://github.com/ExaDev/github-runner/commit/d7dface8d78aa7ef6ff0ea54f1909522314965c9))
* **test:** read etcd's health of a member that does not answer ([59731f5](https://github.com/ExaDev/github-runner/commit/59731f546b8e6b34d71e3f96e8048efa466b785a))
* **test:** read the role's report without grep -q under pipefail ([587c863](https://github.com/ExaDev/github-runner/commit/587c8632b6260548df94e5bbbb0d2264a624c6ea))
* **test:** write through a server that is not moving its etcd member ([32e84b0](https://github.com/ExaDev/github-runner/commit/32e84b0bdcd16a2b87ee706aad777f8dff8b7718))

### Tests

* **mesh:** move etcd's members onto the LAN and cut a server off the mesh ([70ae7a1](https://github.com/ExaDev/github-runner/commit/70ae7a13783508fa4241b8801a6b85324eedaa2e))

## [3.2.2](https://github.com/ExaDev/github-runner/compare/v3.2.1...v3.2.2) (2026-11-15)

### Bug Fixes

* **github_runner_cluster:** bound the wedge probes and read the agent's age live ([9e89d4c](https://github.com/ExaDev/github-runner/commit/9e89d4caf84ae4c588f44582f400392b9f6972dd))
* **github_runner_cluster:** confirm a wedged Colima profile before stopping it ([64a54fb](https://github.com/ExaDev/github-runner/commit/64a54fb9dfd0514546cb2828f564fdfaee5824ab))
* **github_runner_cluster:** keep the stop's context check from failing hosts ([1b7cc96](https://github.com/ExaDev/github-runner/commit/1b7cc967d55c9162046a26858f3fc10ad71130e3))
* **github_runner_cluster:** recognise a supervisor that cannot run by its message ([919347d](https://github.com/ExaDev/github-runner/commit/919347dcd82c2ca1590ad23e163f0475d596b26d))
* **github_runner_cluster:** say how young a booting agent is, and let a started VM answer ([88777a1](https://github.com/ExaDev/github-runner/commit/88777a1fc0a7a48f4dd5a7a99893ca82d228282f))
* **github_runner_cluster:** stop a wedged Colima profile before starting it ([9d8f947](https://github.com/ExaDev/github-runner/commit/9d8f9474a917a51a99272aeaf138e16caeade2be))

### Tests

* **github_runner_cluster:** test the colima home against the context correctly ([9468971](https://github.com/ExaDev/github-runner/commit/9468971902b3237af5f342548ca4101173165ce4))

## [3.2.1](https://github.com/ExaDev/github-runner/compare/v3.2.0...v3.2.1) (2026-11-12)

### Documentation

* move operational detail out of the README into docs ([4bee0e5](https://github.com/ExaDev/github-runner/commit/4bee0e595e05b3485e811603cdd9281c08f46d86))
* point section references at the docs files that hold them ([f8fbca9](https://github.com/ExaDev/github-runner/commit/f8fbca92fd01fb1154898dc3580a272649babf66))

### Tests

* read the Colima kernel note from its docs file ([c2a1f23](https://github.com/ExaDev/github-runner/commit/c2a1f237932b65e491aac3abb755161451cbd8ca))

## [3.2.0](https://github.com/ExaDev/github-runner/compare/v3.1.2...v3.2.0) (2026-11-11)

### Features

* **arc:** remove the scale sets whose profiles have left the inventory ([f0f090a](https://github.com/ExaDev/github-runner/commit/f0f090a606cdb61f90e3dcb2876a886b3da6d58f))

## [3.1.2](https://github.com/ExaDev/github-runner/compare/v3.1.1...v3.1.2) (2026-11-09)

### Bug Fixes

* **cluster:** refresh the package index before installing the ping in a new Colima VM ([1789cf8](https://github.com/ExaDev/github-runner/commit/1789cf8e41b3a660b3c3b1bc7c9a2b4fa20553a5))

## [3.1.1](https://github.com/ExaDev/github-runner/compare/v3.1.0...v3.1.1) (2026-11-09)

### Bug Fixes

* **cluster:** install the ping the route guard probes with in the Colima VM ([12ae7dc](https://github.com/ExaDev/github-runner/commit/12ae7dc4915631f9e63d32e75dcae12d57266f6d))
* **cluster:** make the route guard timer fire on its interval ([a543793](https://github.com/ExaDev/github-runner/commit/a543793adb5a0773f7991ffbaa87787823936eee))

### Tests

* **cluster:** count the ping package read as a read-only call ([c4232ef](https://github.com/ExaDev/github-runner/commit/c4232efd11f0b9f4419a2d4317a35b26f2b0d0a8))

## [3.1.0](https://github.com/ExaDev/github-runner/compare/v3.0.0...v3.1.0) (2026-11-09)

### Features

* **cluster:** add the Colima VM default route guard script ([3150550](https://github.com/ExaDev/github-runner/commit/3150550d5c147ee885024c3aaf910c3a7119ce84))
* **cluster:** install the default route guard in the Colima VM ([6a8eaa5](https://github.com/ExaDev/github-runner/commit/6a8eaa5f39568a6321bad9784f5368db6a4da585))

### Tests

* **cluster:** cover the Colima VM default route guard ([a197401](https://github.com/ExaDev/github-runner/commit/a197401d369953c3343b82278dae631a2416dc6b))
* **cluster:** cover the route guard install through the role ([7748152](https://github.com/ExaDev/github-runner/commit/77481528e8e1f5e7362b612b752640dfdbb84940))
* **cluster:** keep the launchd system-domain check off the VM's systemd paths ([fc553b4](https://github.com/ExaDev/github-runner/commit/fc553b487ed169338eaddeeb4e9bdc2aa9898ef1))

## [3.0.0](https://github.com/ExaDev/github-runner/compare/v2.45.1...v3.0.0) (2026-11-09)

### ⚠ BREAKING CHANGES

* **cluster:** the roles github_runner_host_tools, github_runner_macos_host and
github_runner_linux_host are removed, with every variable they read (github_runner_host_tools_*,
github_runner_macos_host_*, github_runner_linux_host_*), the host_tools and macos_host filter
plugins, the networkmanager_connectivity, connectivity_transaction, connectivity_watchdog,
networkmanager_metric_plan and networkmanager_metric_transaction modules, and the three baseline
plays of exadev.github_runner.site. The operator now provides the host baseline before the play
runs. github_runner_linux_host_k3s_prerequisites is renamed
github_runner_cluster_k3s_prerequisites and
github_runner_linux_host_containerd_apparmor_stacking_fix is renamed
github_runner_cluster_containerd_apparmor_stacking_fix; the other github_runner_linux_host_*
variables have no replacement here.

### Features

* **cluster:** prepare a Linux host for k3s in either node mode ([2628f2a](https://github.com/ExaDev/github-runner/commit/2628f2a7411c9da407fda21ff8250fd1d2503e9d))

### Code Refactoring

* **cluster:** remove the host baseline roles from the collection ([8504d12](https://github.com/ExaDev/github-runner/commit/8504d12d7fc011d508c0a5aaa2ffc0f17270cfc1))

### Documentation

* state what each host must already have ([107ae34](https://github.com/ExaDev/github-runner/commit/107ae347800121c694376b145eaa2318a5ab510d))
* stop naming a private repository in the README ([b849028](https://github.com/ExaDev/github-runner/commit/b849028c636c1c89b85c305f3bc1a666bf93c382))

### Tests

* remove the isolated NetworkManager fixture ([2b948e1](https://github.com/ExaDev/github-runner/commit/2b948e14e3c6b53aac27275009722ffdd131e4c1))

## [2.45.1](https://github.com/ExaDev/github-runner/compare/v2.45.0...v2.45.1) (2026-11-08)

### Bug Fixes

* deregister a disabled macOS runner from GitHub ([ebc4cd0](https://github.com/ExaDev/github-runner/commit/ebc4cd0a986042aea79aaf39934f0ac69e5f8f72))
* describe the macOS runner as persistent in its argument spec ([c53e970](https://github.com/ExaDev/github-runner/commit/c53e9704dc915e3617f7e041403b1d2badbcc41a))
* refuse to install the Apple Silicon runner on another architecture ([7533bf8](https://github.com/ExaDev/github-runner/commit/7533bf8b612e9257950ccc65e29c4cae18466209))
* remove the prior macOS runner installation as root ([1e5ceea](https://github.com/ExaDev/github-runner/commit/1e5ceea3f4f811de9fa96b89cc44e90a1b3454d9))
* restart the macOS runner service after an upgrade or registration ([dec6eb9](https://github.com/ExaDev/github-runner/commit/dec6eb9d65c8dd07f0c385cd751fef95699d6397))

## [2.45.0](https://github.com/ExaDev/github-runner/compare/v2.44.2...v2.45.0) (2026-11-07)

### Features

* **host:** add a guarded NetworkManager connectivity change with host-owned rollback ([6980511](https://github.com/ExaDev/github-runner/commit/6980511184ceabb61d34706f24cfdec98a6b267a))
* **host:** plan route metrics read-only and bind the metric transaction to one daemon ([1bf598f](https://github.com/ExaDev/github-runner/commit/1bf598fd0ff1adac1411cd67f30bb95aed86d092))

### Tests

* **host:** add an isolated NetworkManager fixture and a KVM harness that runs it ([c23cf94](https://github.com/ExaDev/github-runner/commit/c23cf94a7e054bc77d7584908ab0193c46ed718f))
* **host:** write the connectivity module playbook per test and fix the harness script lint ([64b229a](https://github.com/ExaDev/github-runner/commit/64b229a8d36cde9f497c00751c237c5642c4a4cc))

## [2.44.2](https://github.com/ExaDev/github-runner/compare/v2.44.1...v2.44.2) (2026-11-07)

### Bug Fixes

* **role:** never choose a cordoned standby as the voter that comes in ([2f758e8](https://github.com/ExaDev/github-runner/commit/2f758e8ea3506276961330af9232ffc8e723cce2))

## [2.44.1](https://github.com/ExaDev/github-runner/compare/v2.44.0...v2.44.1) (2026-11-05)

### Bug Fixes

* remove orphaned mesh test containers ([b58f4dd](https://github.com/ExaDev/github-runner/commit/b58f4dd72b5fe1dfcba05a5311d9088719e9356d))

### Tests

* capture etcd peer metrics on mesh failure ([099868c](https://github.com/ExaDev/github-runner/commit/099868c4c4af122c92865837462f06e490673586))

## [2.44.0](https://github.com/ExaDev/github-runner/compare/v2.43.2...v2.44.0) (2026-11-05)

### Features

* compare published role images on one runner ([7a8ab6e](https://github.com/ExaDev/github-runner/commit/7a8ab6e77909e5052453b21429836456702651db))

## [2.43.2](https://github.com/ExaDev/github-runner/compare/v2.43.1...v2.43.2) (2026-11-05)

### Bug Fixes

* keep autoscaler canary polls schedulable ([3aacf0e](https://github.com/ExaDev/github-runner/commit/3aacf0e37890b657d55acb4162cb83e52eb2ca9e))

## [2.43.1](https://github.com/ExaDev/github-runner/compare/v2.43.0...v2.43.1) (2026-11-05)

### Bug Fixes

* create and verify macOS runner role account ([759263d](https://github.com/ExaDev/github-runner/commit/759263dc56d89fe3f50560776f3fd23e432db829))

## [2.43.0](https://github.com/ExaDev/github-runner/compare/v2.42.1...v2.43.0) (2026-11-05)

### Features

* allow heartbeat API endpoint injection ([c509fad](https://github.com/ExaDev/github-runner/commit/c509fad187c57cc62eb903196017e4fa3180e717))

### Reverts

* Revert "feat: allow heartbeat API endpoint injection" ([183f8a4](https://github.com/ExaDev/github-runner/commit/183f8a40b5d37b8c4f4e97f2d1a0604a9040e2cb))

### Tests

* check autoscaler pod security parity ([447865f](https://github.com/ExaDev/github-runner/commit/447865f7ddd7871bc5718589b3b8556a71066a8b))
* compare published recovery and renewal images ([b453fe4](https://github.com/ExaDev/github-runner/commit/b453fe462e9fe2d5246ae8064ba046691fe90169))
* exercise published autoscaler in kind ([81d766e](https://github.com/ExaDev/github-runner/commit/81d766ec3763339ccbae37a65a0ae7172d2b0ac6))

## [2.42.1](https://github.com/ExaDev/github-runner/compare/v2.42.0...v2.42.1) (2026-11-05)

### Bug Fixes

* support first-install macOS runner checks ([daef86f](https://github.com/ExaDev/github-runner/commit/daef86f9a8731544ff519002358974391e35daa4))

## [2.42.0](https://github.com/ExaDev/github-runner/compare/v2.41.0...v2.42.0) (2026-11-05)

### Features

* add published fleet role image canary ([dad6cb7](https://github.com/ExaDev/github-runner/commit/dad6cb77c8c67999583bada5db86fa07add51fc1))

## [2.41.0](https://github.com/ExaDev/github-runner/compare/v2.40.1...v2.41.0) (2026-11-05)

### Features

* test published role images in mesh ([b5228a3](https://github.com/ExaDev/github-runner/commit/b5228a3eea2c4eaeb65a38a02df53cc96e618833))

## [2.40.1](https://github.com/ExaDev/github-runner/compare/v2.40.0...v2.40.1) (2026-11-05)

### Bug Fixes

* load runner key during check mode ([8633334](https://github.com/ExaDev/github-runner/commit/863333458d958e01a85ad91f3e8e7212fff7cfee))

## [2.40.0](https://github.com/ExaDev/github-runner/compare/v2.39.0...v2.40.0) (2026-11-05)

### Features

* **regrade:** let a named holder take and release the Lease with annotations ([7b5b96b](https://github.com/ExaDev/github-runner/commit/7b5b96bc6e907320abf0be65ba4e8f6871e5f3de))
* **role:** carry out a voter swap, by decision or by command ([b9fb667](https://github.com/ExaDev/github-runner/commit/b9fb66724cf143137c533be32ba44aedec67f573))

### Bug Fixes

* **cluster:** finish the demotion of a server whose datastore holds k3s's tombstone ([7214647](https://github.com/ExaDev/github-runner/commit/721464748a408d818fc066b3e3eb7295db91aebc))
* **cluster:** give a Docker bootstrap host's agent a server to join ([9408fa9](https://github.com/ExaDev/github-runner/commit/9408fa9dfaf5ac1bf22a43ce6a882d8685c903fc))
* **role:** count a stepped-down member that etcd still lists when gating the removal ([7464ef2](https://github.com/ExaDev/github-runner/commit/7464ef2e00fe12e939e4f849ac0b374ffb7d75f1))
* **role:** finish a removed server whose step-down failed as an agent ([2cd4bf7](https://github.com/ExaDev/github-runner/commit/2cd4bf7763e9ff0f461d558221f43310d73689d5))
* **role:** report the start of a Docker host's running container when a step is taken again ([a53cfb8](https://github.com/ExaDev/github-runner/commit/a53cfb871c4a92324fe1a1da65347ff16c7e0c0c))
* **role:** take etcd's own membership as proof that the outgoing member has gone ([e091792](https://github.com/ExaDev/github-runner/commit/e0917929403181cab26acf20ae8a8ddce0224ec6))
* **role:** tell the outgoing actuator that etcd no longer lists its member ([0b046d8](https://github.com/ExaDev/github-runner/commit/0b046d8833e80628ba322dec9d11baedf5303b3c))

### Tests

* **mesh:** allow one leader election in the writes made through a swap ([9c6072d](https://github.com/ExaDev/github-runner/commit/9c6072d28a4fb242a770511c8c90930e7eb943e3))
* **mesh:** judge a voter a swap did not touch by its swap markers, not by lacking the voter labels ([5edfd9f](https://github.com/ExaDev/github-runner/commit/5edfd9fcb88c216462fcab33fc68c78433ac3a80))
* **mesh:** keep etcd on memory in the server's data volume, not a tmpfs over its datastore ([75d41de](https://github.com/ExaDev/github-runner/commit/75d41de5244244e2c4ace9584474c18d027a9301))
* **mesh:** print the demoted server's agent container when a scenario fails ([60883ee](https://github.com/ExaDev/github-runner/commit/60883eed35feda286e64b9ff67df4d0fc75e3388))
* **mesh:** run the controller's own swap in a scenario of its own at the default period ([71fa77f](https://github.com/ExaDev/github-runner/commit/71fa77f52acde6f7984d3e1151a99958512f9df8))
* **mesh:** run the role controller's voter swap against real k3s and etcd ([6af249c](https://github.com/ExaDev/github-runner/commit/6af249ce1e8b33777b519b2f2ee8839130b9d868))
* **mesh:** sample the swap at the role's default period and bound it by its steps ([46a54e6](https://github.com/ExaDev/github-runner/commit/46a54e68fae7db31b55c9c2334e02f94ff8eeede))
* **mesh:** wait for a joined member's etcd to answer before reading its cluster ID ([54b216e](https://github.com/ExaDev/github-runner/commit/54b216e7f4fe651d3370c06dee426eaba86837d6))
* **regrade:** check that releasing the Lease clears the annotations it was taken with ([5fcba5f](https://github.com/ExaDev/github-runner/commit/5fcba5f224e5a2840099ced849e13f9109f564c8))
* **role:** hold the swap tests to the stand-in's call names and an unchanged step start ([addd7e4](https://github.com/ExaDev/github-runner/commit/addd7e4bec524ce5b4bf1757d965eb889f434fb2))
* **role:** run the swap module and the controller's new settings in the image smoke test ([2069049](https://github.com/ExaDev/github-runner/commit/2069049fa16ec49ccec2ad47940fe27ea3a68096))

### Continuous Integration

* **mesh:** derive the controller-swap timeout from its operation bounds ([bfada03](https://github.com/ExaDev/github-runner/commit/bfada03bd0b96f45a9985aa90f49a0b4079e4c6f))

## [2.39.0](https://github.com/ExaDev/github-runner/compare/v2.38.0...v2.39.0) (2026-11-05)

### Features

* provision managed macOS Actions runners ([48c19b3](https://github.com/ExaDev/github-runner/commit/48c19b30a0aa3e63d4a63b95c8af4b1f3eb8f5f2))

### Bug Fixes

* isolate macOS runner account and scope ([bfed4e2](https://github.com/ExaDev/github-runner/commit/bfed4e2bb4a108c2b7d24053884f49256b8fc601))
* isolate macOS runner deployment ([d0bb426](https://github.com/ExaDev/github-runner/commit/d0bb426825e25b9d84f3601586cd3edfbb0d2f90))
* keep runner registration token off argv ([fd18766](https://github.com/ExaDev/github-runner/commit/fd18766e4882caa08d9aca1bcc93e05f49725611))
* restrict macOS runner to one repository ([20ba737](https://github.com/ExaDev/github-runner/commit/20ba7371c787bd799df8590bea19860742cd35bb))
* stop runner before replacement ([8ac4376](https://github.com/ExaDev/github-runner/commit/8ac4376c3c1214b046f72b18c0bf7d6beb1dfa7f))

## [2.38.0](https://github.com/ExaDev/github-runner/compare/v2.37.0...v2.38.0) (2026-11-04)

### Features

* **cluster:** switch a Docker host's role from the same actuator ([5f00a46](https://github.com/ExaDev/github-runner/commit/5f00a46c44e3f30987fc87ed9de3e0083b5f9afb))
* **tool-images:** build the runner image with other runner ids ([f63fbfe](https://github.com/ExaDev/github-runner/commit/f63fbfe6ffe1fe9682eafc941aba6d3751786f8d))

### Bug Fixes

* **cluster:** apply the role actuator's credential once the other server's API serves ([e94e54b](https://github.com/ExaDev/github-runner/commit/e94e54ba2770635f00dc168e806955b18ab98502))
* **cluster:** apply the role actuator's credential server-side ([a901230](https://github.com/ExaDev/github-runner/commit/a9012307af9b360212cf99f4c757588f9562e0d5))
* **cluster:** install util-linux flock in the role actuator's image ([0498b5e](https://github.com/ExaDev/github-runner/commit/0498b5e0197f1f9b97650ffb20e511a7ed37af36))
* **cluster:** make the role actuator's watch report a finished demotion again when the API lost it ([9c0a694](https://github.com/ExaDev/github-runner/commit/9c0a6944cf8b5ef780c8392cb2bdad4fffe20681))
* **cluster:** run the role actuator's Compose commands with the files in use ([3735321](https://github.com/ExaDev/github-runner/commit/3735321c083380cfab1162837d900b9b8d870bf1))
* **cluster:** take the role actuator's report ConfigMap as it is when another host created it ([d892857](https://github.com/ExaDev/github-runner/commit/d892857c717e81666636ad2082ab473e324cf8e1))

### Code Refactoring

* **cluster:** copy a node's identity between containers and volumes with one script ([8fba6fb](https://github.com/ExaDev/github-runner/commit/8fba6fb6102bf75ff7cce08a9f7d5d257dde97f0))
* **cluster:** set up the role actuator's credential from task files any platform can include ([f6e88f0](https://github.com/ExaDev/github-runner/commit/f6e88f02fbb531491b27dc7cdb4c0520b114c344))

### Tests

* **mesh:** apply the platform namespace in the role_controller scenario ([bb68591](https://github.com/ExaDev/github-runner/commit/bb68591a881468fa61e9388a05549670a0836694))
* **mesh:** demote a Docker server through its role actuator and promote it again ([d4a480b](https://github.com/ExaDev/github-runner/commit/d4a480b88e46510a901adad7f7ff07cd36cdd69f))
* **mesh:** dump the role actuator's state, logs and reports when a scenario fails ([ffb8b56](https://github.com/ExaDev/github-runner/commit/ffb8b56141115b9d4ddde9f2c1628a728dd84a39))

## [2.37.0](https://github.com/ExaDev/github-runner/compare/v2.36.1...v2.37.0) (2026-11-04)

### Features

* **cluster:** switch a native host's role from a host-side actuator driven by its Node ([103d9b3](https://github.com/ExaDev/github-runner/commit/103d9b38792cfd50f017bc7313dbf164b77b3691))

### Bug Fixes

* **cluster:** load the role actuator's watcher tasks only on a host that runs it ([e62d5af](https://github.com/ExaDev/github-runner/commit/e62d5af3822a4c34d5e64ae7be47e44366c86d1f))
* **cluster:** pass the role actuator's credential to kubectl through docker exec --interactive ([ceca161](https://github.com/ExaDev/github-runner/commit/ceca161682562801c54dfa0b63da7322b2445a3b))
* **cluster:** write the role actuator's unit under --check, as the regrade unit is ([257fdb8](https://github.com/ExaDev/github-runner/commit/257fdb8a9aaa8b0679916033e1530e5204c66c3c))

### Code Refactoring

* **cluster:** derive the API servers a host's helpers reach the cluster through once ([2eb4f14](https://github.com/ExaDev/github-runner/commit/2eb4f143a80ddc9f69ffb662f63cfe5b1180e9bf))

### Tests

* **cluster:** check the role actuator leaves a refused step to the controller ([c4a64ba](https://github.com/ExaDev/github-runner/commit/c4a64ba3e8bafe029c8a589ac8bd011c9048e981))
* **cluster:** count the role actuator's unit among the native templates ([0e1a8b8](https://github.com/ExaDev/github-runner/commit/0e1a8b811f95c690301837c13a6b4387fb2b8411))
* **cluster:** expect the native switch to start each unit through the role actuator ([4c40236](https://github.com/ExaDev/github-runner/commit/4c40236a5b2d9ddc68bdecf48b93007c034601da))
* **mesh:** switch a native standby through its role actuator with real k3s ([33f9f18](https://github.com/ExaDev/github-runner/commit/33f9f18eba488c9930855692b7fecbcd86dd939e))
* **mesh:** wait for the demoted agent by its Ready condition and a fresh node lease ([f0b7e9c](https://github.com/ExaDev/github-runner/commit/f0b7e9c463dcdfe281920485d2100287742f9792))

## [2.36.1](https://github.com/ExaDev/github-runner/compare/v2.36.0...v2.36.1) (2026-11-04)

### Bug Fixes

* **ci:** count the task files a role's task file includes when dealing unit shards ([7be9572](https://github.com/ExaDev/github-runner/commit/7be9572741ce486fb19983c3e9f3c729332d1ede))

## [2.36.0](https://github.com/ExaDev/github-runner/compare/v2.35.1...v2.36.0) (2026-11-04)

### Features

* **cluster:** record a Docker host's role on the host and keep it across runs ([5f6d2bf](https://github.com/ExaDev/github-runner/commit/5f6d2bf4b9c1de865b456ae105349ebeddff1fa2))

### Bug Fixes

* **cluster:** count a host by its recorded role in the restart guard's quorum ([e07b614](https://github.com/ExaDev/github-runner/commit/e07b614ee357cbfcbd88c359e8fe7fabe44edbce))
* **cluster:** follow the recorded role in the restart guard and a Colima resize ([62dcdaf](https://github.com/ExaDev/github-runner/commit/62dcdaff79eca05d2efbd3e492f13fdf5978d60f))

### Code Refactoring

* **cluster:** judge the role controller's Lease with the regrade guard's expiry rule ([e05b247](https://github.com/ExaDev/github-runner/commit/e05b247f027ab0b0f67dc9726785e163c6aa31fe))

### Tests

* **cluster:** cover the recorded Docker role and its Lease guard ([693a9bf](https://github.com/ExaDev/github-runner/commit/693a9bfd027c3734a3eceb8abf71c2ce197b5666))
* **cluster:** tell a recorded role written over from one left alone ([3ef8937](https://github.com/ExaDev/github-runner/commit/3ef8937d45a3f45d7e8f2ef7cbd6842c90ecf1ff))
* **mesh:** decide each host's role before the recreate report reads its container ([8746be2](https://github.com/ExaDev/github-runner/commit/8746be23e0c333fd8bf18e0a25b91f4f1440ebf3))

## [2.35.1](https://github.com/ExaDev/github-runner/compare/v2.35.0...v2.35.1) (2026-11-04)

### Bug Fixes

* **role:** keep a Colima VM's set memory within what its host can spare ([03eff7e](https://github.com/ExaDev/github-runner/commit/03eff7ea95788ed72f8e3fb917935df194bbde09)), closes [#208](https://github.com/ExaDev/github-runner/issues/208)

## [2.35.0](https://github.com/ExaDev/github-runner/compare/v2.34.0...v2.35.0) (2026-11-03)

### Features

* **role:** derive a Colima node VM's memory from what its host must keep ([5c61236](https://github.com/ExaDev/github-runner/commit/5c612361c8ba63f1016c5c0b124a4537fe86c2e0))
* **role:** size a Colima node VM from the inventory through the quorum guard ([8f81c0a](https://github.com/ExaDev/github-runner/commit/8f81c0a2b17d3ee9b037d364e136a81e2d84e929)), closes [#208](https://github.com/ExaDev/github-runner/issues/208)

### Code Refactoring

* **role:** share the quorum guard between steps that restart a node ([f344b11](https://github.com/ExaDev/github-runner/commit/f344b11b2496526e06291ca75f939b950a7ac0bd))

### Documentation

* **role:** name the host memory fact without reading it from the defaults ([52d0d47](https://github.com/ExaDev/github-runner/commit/52d0d47c5ffa33b5c6c86b512ac8a1343a3fe7a1))

### Tests

* **role:** count the drain's refusal wording among the native role's derived defaults ([456d527](https://github.com/ExaDev/github-runner/commit/456d5276e28efa24965c4f37e305adfdcb90d518))

## [2.34.0](https://github.com/ExaDev/github-runner/compare/v2.33.0...v2.34.0) (2026-11-03)

### Features

* **cluster:** mount the host's role directory read-only into both node services ([d06b10d](https://github.com/ExaDev/github-runner/commit/d06b10da5362e03c0477e60cba809b44fcbd7df0))

### Bug Fixes

* **cluster:** keep a native server whose etcd member was removed from starting ([d6b5c71](https://github.com/ExaDev/github-runner/commit/d6b5c71a1e79b295b6b8c2f9da2de57877d2fd1b))
* **cluster:** never start a second cluster from a former member ([c5af039](https://github.com/ExaDev/github-runner/commit/c5af0394c2d97044bb2d5bbeb35a5714fef5066b))

### Documentation

* **cluster:** describe the role directory and the guards for a former member ([88f6fc4](https://github.com/ExaDev/github-runner/commit/88f6fc4a04b1799502f7dd97661f5261c8fe9ac9))

### Tests

* **cluster:** read the native server condition from one run of the role ([472f1b6](https://github.com/ExaDev/github-runner/commit/472f1b6c24705e5d4dfb2f190d7a5aa70a80cd19))
* **mesh:** add the rejoin scenario for a former member of the cluster ([f2d91de](https://github.com/ExaDev/github-runner/commit/f2d91de0ba1de05913a161f41cecaf205a20f41d))

## [2.33.0](https://github.com/ExaDev/github-runner/compare/v2.32.0...v2.33.0) (2026-11-03)

### Features

* **regrade:** let the holder of the Lease renew it ([4414161](https://github.com/ExaDev/github-runner/commit/4414161e8a62db7349c9a6da4ddd2e3a3300eeb6))
* **role:** judge a voter by etcd's own vote, not by its label ([4d1d640](https://github.com/ExaDev/github-runner/commit/4d1d64070dae63a74614b0c3567998f14d177ec5))

## [2.32.0](https://github.com/ExaDev/github-runner/compare/v2.31.0...v2.32.0) (2026-11-03)

### Features

* **arc:** leave a role swap's nodes and regraded servers alone in node-recovery ([d2ce821](https://github.com/ExaDev/github-runner/commit/d2ce8211689008ca1ca5054c638904717cd79e71)), closes [#183](https://github.com/ExaDev/github-runner/issues/183)
* **arc:** let node-recovery read the regrade Lease and take the regrade level label ([5d692cf](https://github.com/ExaDev/github-runner/commit/5d692cfd3e7fbab5e7bbaa9b32c343a260236c36))

## [2.31.0](https://github.com/ExaDev/github-runner/compare/v2.30.2...v2.31.0) (2026-11-03)

### Features

* **role:** say when a host's memory pressure is unknown ([3188c8d](https://github.com/ExaDev/github-runner/commit/3188c8db7f32a1290f9b230791c59a67a4a77429))

### Bug Fixes

* **role:** take no pressure reading from a pressure file the kernel refuses to read ([2e0dcdf](https://github.com/ExaDev/github-runner/commit/2e0dcdf745281162aff3b802c38138421eb4baed))

## [2.30.2](https://github.com/ExaDev/github-runner/compare/v2.30.1...v2.30.2) (2026-11-03)

### Bug Fixes

* **macos-host:** refresh Tailscale only where it is behind and run the formula from its keg ([2888a42](https://github.com/ExaDev/github-runner/commit/2888a425c15a8819d82db60054e131decb8a3157))

### Tests

* **macos-host:** stand in for the app's own binary behind the wrapper script ([d9aed1d](https://github.com/ExaDev/github-runner/commit/d9aed1dd4aa994222c52870fca47cfc9f2fd5239))

## [2.30.1](https://github.com/ExaDev/github-runner/compare/v2.30.0...v2.30.1) (2026-11-03)

### Bug Fixes

* **ci:** deal unit-test shards by the work each module does ([e779aa8](https://github.com/ExaDev/github-runner/commit/e779aa842f29cedb343c6f42a5448997e3fc449a))

## [2.30.0](https://github.com/ExaDev/github-runner/compare/v2.29.0...v2.30.0) (2026-11-03)

### Features

* **role:** attribute each unfit verdict to the node at fault for it ([146ff4a](https://github.com/ExaDev/github-runner/commit/146ff4ad0873b22d1eecba536ac470ccd13103e5))

### Tests

* **role:** check the slow voter's peers' verdicts are attributed to it ([43b8296](https://github.com/ExaDev/github-runner/commit/43b829689c6bee567f840ab618588b012cdcdb62))

## [2.29.0](https://github.com/ExaDev/github-runner/compare/v2.28.3...v2.29.0) (2026-11-03)

### Features

* **cluster:** publish the medium of each host's link as a Node label ([f156bd1](https://github.com/ExaDev/github-runner/commit/f156bd12533c80a75c5c72503c1cd98c3a2073b0))
* **role:** report the link medium the cluster role labelled each node with ([06f8977](https://github.com/ExaDev/github-runner/commit/06f89779118d04c999ff67d7cc167bcc84f61bd3))

## [2.28.3](https://github.com/ExaDev/github-runner/compare/v2.28.2...v2.28.3) (2026-11-03)

### Bug Fixes

* **cluster:** read node readiness under check mode so the wait can judge it ([962caff](https://github.com/ExaDev/github-runner/commit/962caff5dddc5be48656512e3f83140fab782499))

## [2.28.2](https://github.com/ExaDev/github-runner/compare/v2.28.1...v2.28.2) (2026-11-03)

### Bug Fixes

* **arc:** read the node pressure reporter's figures from its own procfs ([66969b9](https://github.com/ExaDev/github-runner/commit/66969b91bf8253d458a3a2605d7a7e48f585afbd))
* **arc:** run the role controller's probe only on voters and eligible hosts ([2c707ce](https://github.com/ExaDev/github-runner/commit/2c707ceffde2aa588c00fc88c4e1a81a1d089ad9))

## [2.28.1](https://github.com/ExaDev/github-runner/compare/v2.28.0...v2.28.1) (2026-11-03)

### Bug Fixes

* **cluster:** wait only for the nodes the inventory manages ([e0cdba7](https://github.com/ExaDev/github-runner/commit/e0cdba7df74cd3505921c7a59c985ccf2ae3a351))

### Documentation

* **cluster:** say which nodes the wait for Ready covers ([dbc4390](https://github.com/ExaDev/github-runner/commit/dbc4390fd696d7f1ae9b9439552fee07e6fecc13))

### Tests

* **cluster:** run the wait for nodes and its rescue against a kubectl stand-in ([52ae6b1](https://github.com/ExaDev/github-runner/commit/52ae6b1abb97fbe44f46f9b07457013008511342))

## [2.28.0](https://github.com/ExaDev/github-runner/compare/v2.27.2...v2.28.0) (2026-11-03)

### Features

* **native:** regrade a native server under memory pressure with a systemd actuator ([0294862](https://github.com/ExaDev/github-runner/commit/0294862f361cc38d449acc6f79a914a063721fe7)), closes [#181](https://github.com/ExaDev/github-runner/issues/181)
* **regrade:** reach the cluster through the first candidate server that answers ([264092c](https://github.com/ExaDev/github-runner/commit/264092cb25dd13d8ad346c5f0a457b0dc10032e2))

### Bug Fixes

* **native:** give each k3s unit a runtime directory of its own ([7156268](https://github.com/ExaDev/github-runner/commit/715626888177dcd63171a87d93db5eaf5c5205bc))

### Code Refactoring

* **regrade:** share the k3s actuator's levels, records and restart ([f7b018e](https://github.com/ExaDev/github-runner/commit/f7b018e744bf1796bfbb7c8ad3919740aa0cd91a))

### Tests

* **mesh:** step the native server down to etcd-only and back under pressure ([9800b6f](https://github.com/ExaDev/github-runner/commit/9800b6fbf8ec8f3b22bf2f967a46f1e71119ab28)), closes [#181](https://github.com/ExaDev/github-runner/issues/181)
* **regrade:** read the settings file back with one shared helper ([3f7bf02](https://github.com/ExaDev/github-runner/commit/3f7bf02e1270ca1c184a0e8aea687c2c56625c21))

### Continuous Integration

* run every unit test module in a shard before failing it ([803e8b7](https://github.com/ExaDev/github-runner/commit/803e8b7de62d27082f8b24c7efdddc1b9f13e152))

## [2.27.2](https://github.com/ExaDev/github-runner/compare/v2.27.1...v2.27.2) (2026-11-03)

### Tests

* **mesh:** assert host_network nodes advertise only addresses of their own VM ([43785c4](https://github.com/ExaDev/github-runner/commit/43785c407c5a9f02e97ad65233d78993fb80acf5))
* **mesh:** drop STUN in the host_network VMs so nodes advertise only their own addresses ([543d4b8](https://github.com/ExaDev/github-runner/commit/543d4b8ad89d8ee5073057250eb3af4e17fc83c7))

## [2.27.1](https://github.com/ExaDev/github-runner/compare/v2.27.0...v2.27.1) (2026-11-03)

### Bug Fixes

* **cluster:** name only the Compose files the host has when checking a deploy ([98861a6](https://github.com/ExaDev/github-runner/commit/98861a65eabce9fbcd2c645615b36769401d5df0))

### Tests

* **cluster:** follow the agent's Compose start into its own task file ([d93d607](https://github.com/ExaDev/github-runner/commit/d93d607930506daa145f7e568fef19d4a95bf5e3))
* **role:** check a deploy on hosts that lack the node-labels Compose file ([3e2eae7](https://github.com/ExaDev/github-runner/commit/3e2eae79c6bfc6bd55c405036801b51e8037a6ff))

## [2.27.0](https://github.com/ExaDev/github-runner/compare/v2.26.2...v2.27.0) (2026-11-03)

### Features

* **host-tools:** add variables that are a share of the host's CPUs, for the shell and for mise ([359d4d3](https://github.com/ExaDev/github-runner/commit/359d4d368185da47b6e67499a65081fd93066aba))

## [2.26.2](https://github.com/ExaDev/github-runner/compare/v2.26.1...v2.26.2) (2026-11-03)

### Tests

* **mesh:** wait for the Docker servers to serve before the native host's run ([fbb2f38](https://github.com/ExaDev/github-runner/commit/fbb2f38b95ead502f532dcf9e7146ec8c9748d2b))

### Continuous Integration

* install Galaxy collections without the response cache ([2fe4121](https://github.com/ExaDev/github-runner/commit/2fe4121ae530ca9edb6d37d257c799aa4c76004c))

## [2.26.1](https://github.com/ExaDev/github-runner/compare/v2.26.0...v2.26.1) (2026-11-03)

### Bug Fixes

* **host-tools:** put Homebrew and mise on PATH for a non-interactive bash ([7b7aa8e](https://github.com/ExaDev/github-runner/commit/7b7aa8ec370fa133124f2f69291b7d8ae897eef2))

## [2.26.0](https://github.com/ExaDev/github-runner/compare/v2.25.0...v2.26.0) (2026-11-03)

### Features

* **arc:** install the role controller and its probe, off by default ([8fd02fe](https://github.com/ExaDev/github-runner/commit/8fd02fe3b48b6bb4897eea079815f8d0b9827730))
* **cluster:** check the voter target and the hosts marked eligible for the role controller ([ce055bc](https://github.com/ExaDev/github-runner/commit/ce055bc9d48dabc5eda21ab59c09685097bb594d))
* **cluster:** publish which hosts are eligible and pinned as Node labels ([322f45f](https://github.com/ExaDev/github-runner/commit/322f45f8d377551fe49ab68f79db3183015d5dec))
* **cluster:** switch the role controller on with github_runner_cluster_role_controller ([ea3160e](https://github.com/ExaDev/github-runner/commit/ea3160e33457a6e8579a7abe488c6d3671c11679))
* **heartbeat:** republish the role controller's status beside the autoscaler's ([f236a07](https://github.com/ExaDev/github-runner/commit/f236a070c24cc647fb9fafbb9ad28f380c6d016f))
* **role:** decide which hosts are fit to hold an etcd vote, in dry-run ([1e2bfb6](https://github.com/ExaDev/github-runner/commit/1e2bfb6d2c8ffa1e624f7b79236e7b2faac3572a))
* **role:** sample each node's link, round trips, memory and etcd health for the controller ([d26220c](https://github.com/ExaDev/github-runner/commit/d26220c4edfcbe8a74868826153ddcbe724d5dd6))
* **role:** take each probe reading alone to compare it with one taken by hand ([4b242a6](https://github.com/ExaDev/github-runner/commit/4b242a640f6159ec59fd5a15846db9cf62b40a83))

### Bug Fixes

* **role:** ask the API for two things a sample, and carry on when it refuses one ([b7fed75](https://github.com/ExaDev/github-runner/commit/b7fed75d22e882508264566ee2d0625d0e4df892))
* **role:** count a peer connected when either of etcd's two streams to it is up ([a256633](https://github.com/ExaDev/github-runner/commit/a25663303e1b2808b927cd55567f2d827cb79ecd))
* **role:** pass the probes' entries to jq in files and on standard input ([af55a61](https://github.com/ExaDev/github-runner/commit/af55a613f4042baf3926062bc88f7e90c4e4ee7d))
* **role:** record only on a voter or an eligible host ([682955f](https://github.com/ExaDev/github-runner/commit/682955f17d41289d633ae8d8b935be97e56c3db5))
* **role:** replace the voter at fault, and judge a candidate without the voter it replaces ([b034346](https://github.com/ExaDev/github-runner/commit/b034346e981e0e434f31f522f8b21ca115f9828d))
* **role:** report a voter whose probe has gone quiet as a reason not to act ([732f1c1](https://github.com/ExaDev/github-runner/commit/732f1c1df63f58958182fa7e9682d08abdafcf0f))
* **role:** require the election timeout instead of defaulting it in the controller ([7d41a35](https://github.com/ExaDev/github-runner/commit/7d41a3516a4e1f1e77a2652ae4666bc85705dcbe))

### Tests

* **role:** keep the autoscaler image test to the scripts that image runs ([d5d39a4](https://github.com/ExaDev/github-runner/commit/d5d39a4a813301dd4872beccaf28cf90da5a99bc))
* **role:** publish the controller scenario's labels through the inventory ([e7accd7](https://github.com/ExaDev/github-runner/commit/e7accd77b006c9befd1cdd1cbae6dcd25bf1b741))
* **role:** run the role controller on real k3s with a slow voter and a paused one ([d60b860](https://github.com/ExaDev/github-runner/commit/d60b860a721ccdb9bdb09f3348a8a49d4d6eff1d))

### Build System

* **role:** publish the role controller image with each release ([ed298b3](https://github.com/ExaDev/github-runner/commit/ed298b3e011c7cc04b683504220cbdadfd0d5721))

### Continuous Integration

* **role:** build the role controller image and run the live etcd test on pull requests ([3659359](https://github.com/ExaDev/github-runner/commit/3659359d48a11b3aeef0c86cd7bbb9ccec0216cd))

## [2.25.0](https://github.com/ExaDev/github-runner/compare/v2.24.0...v2.25.0) (2026-11-03)

### Features

* **host-tools:** write mise env variables, and ones below the home directory, to the fleet file ([429a6e7](https://github.com/ExaDev/github-runner/commit/429a6e70f3369e09e5062ee0a8126409516ab2f6))

### Continuous Integration

* **unit-tests:** install a pinned mise for the tests that read mise configuration back ([e33aa68](https://github.com/ExaDev/github-runner/commit/e33aa6878786e99a5f9c2dc39ca0c979f69cc8f1))

## [2.24.0](https://github.com/ExaDev/github-runner/compare/v2.23.0...v2.24.0) (2026-11-03)

### Features

* **cluster:** hold each node to the version rules of its live role ([2a4ee7c](https://github.com/ExaDev/github-runner/commit/2a4ee7c657824f88be1c79d323d81d0d96d6cfee))
* **cluster:** let a native host be a server when the inventory asks ([1b0d49a](https://github.com/ExaDev/github-runner/commit/1b0d49aa979de07626f5795c57743d63052e40a8))
* **cluster:** run a native host as a k3s server and etcd voter ([4f1dbd0](https://github.com/ExaDev/github-runner/commit/4f1dbd0a4451f67941f69d69a1e6ef3b016798c1))

### Tests

* **mesh:** bring the Docker servers up before the native host joins them ([99f2dbc](https://github.com/ExaDev/github-runner/commit/99f2dbcb7894d7d1562553de567d20c7025bcb33))
* **mesh:** name each write of the native promotion uniquely and keep its error ([43a309c](https://github.com/ExaDev/github-runner/commit/43a309c9fc244680fef42b1cd3f3d8f622daccf8))
* **mesh:** promote a native server in place beside the Docker servers ([887790c](https://github.com/ExaDev/github-runner/commit/887790c64ea78a639b9630d772e2a7ce39fedc6b))
* **mesh:** read the native host's node by its own name ([24f3edb](https://github.com/ExaDev/github-runner/commit/24f3edb73480f1ad6cbeb82e1521cac93b3d90b1))
* **native:** seed a running role instead of spending a run to reach it ([3e8792c](https://github.com/ExaDev/github-runner/commit/3e8792cc3aa614d12b30c1a39142d839dde0d28a))
* **native:** split the native server tests into a module of their own ([cb94e2b](https://github.com/ExaDev/github-runner/commit/cb94e2b3f7e3ad24d30dcdccade58114cfb2fac3))

### Continuous Integration

* run the unit tests in five shards and treat the timeout as a hang guard ([03cf224](https://github.com/ExaDev/github-runner/commit/03cf224449b33a491e3d85cae52c1aef447afe44))

## [2.23.0](https://github.com/ExaDev/github-runner/compare/v2.22.0...v2.23.0) (2026-11-03)

### Features

* **host-tools:** add shell variables whose value is a path below the home directory ([508ff75](https://github.com/ExaDev/github-runner/commit/508ff7579bec9f01d49c8c2852612fc3baf2f1bc))

### Bug Fixes

* **host-tools:** write shell variables above the bashrc interactive guard ([0c98b20](https://github.com/ExaDev/github-runner/commit/0c98b2099211d77a09b0da4d381f1431bcc8d1f1))
* **test:** pull the node recovery stand-in image on each kind node ([86f02ce](https://github.com/ExaDev/github-runner/commit/86f02cecc07d0f991dd6520eaae4c49195e3c6ee))
* **test:** quote the etcd role label so shellcheck reads it as a string ([fa96020](https://github.com/ExaDev/github-runner/commit/fa96020092094d69d12e228f42491fc4d5d71793))

### Continuous Integration

* **unit-tests:** install zsh for the tests that read shell startup lines back ([c12ccbe](https://github.com/ExaDev/github-runner/commit/c12ccbef119e209c312c9e545d6eddceb197af5f))

## [2.22.0](https://github.com/ExaDev/github-runner/compare/v2.21.1...v2.22.0) (2026-11-03)

### Features

* **linux-host:** install the AppArmor profile that allows signals under a stacked label ([598cef5](https://github.com/ExaDev/github-runner/commit/598cef597c2934c72fdaa5ad4f916651f9eefa0e))

### Tests

* **linux-host:** cover the AppArmor profile for containerd against a real-shaped host tree ([d1c3e99](https://github.com/ExaDev/github-runner/commit/d1c3e994c4caf4f5d2b0df002a6c07a77ffcb5dd))

## [2.21.1](https://github.com/ExaDev/github-runner/compare/v2.21.0...v2.21.1) (2026-11-03)

### Continuous Integration

* skip the run on main for a tree its pull request already passed ([0a722a1](https://github.com/ExaDev/github-runner/commit/0a722a1e102e67a11ecc8ac602f1172971fc3102))
* stop repeating work the hosted runner has already done ([fa496e2](https://github.com/ExaDev/github-runner/commit/fa496e29e7790c3c2da946bb7a7a5ce264b2f8b3))

## [2.21.0](https://github.com/ExaDev/github-runner/compare/v2.20.1...v2.21.0) (2026-11-03)

### Features

* **cluster:** start the node's Colima profile from a launchd daemon at boot ([1a961bf](https://github.com/ExaDev/github-runner/commit/1a961bfec306844cf4a4254f206e9a175b81bf21))

### Bug Fixes

* **cluster:** check the boot choice in the runtime tasks, not the native node's argument specs ([38b92d2](https://github.com/ExaDev/github-runner/commit/38b92d264c6b86eec0d04c7ecded2264f8467743))

### Documentation

* **cluster:** say why the boot daemon sets HOME ([a894f2b](https://github.com/ExaDev/github-runner/commit/a894f2bde683f2049fa4350bb542801ea1bef3f6))

## [2.20.1](https://github.com/ExaDev/github-runner/compare/v2.20.0...v2.20.1) (2026-11-03)

### Bug Fixes

* **linux-host:** read Wi-Fi devices from sysfs without find ([65dc685](https://github.com/ExaDev/github-runner/commit/65dc685a34336cec33a41384bad3e28162e0461b))

## [2.20.0](https://github.com/ExaDev/github-runner/compare/v2.19.0...v2.20.0) (2026-11-02)

### Features

* **linux-host:** keep Wi-Fi from power saving under systemd-networkd ([5355db6](https://github.com/ExaDev/github-runner/commit/5355db691a1f47569c9d49dcd212ea79ae656488))

## [2.19.0](https://github.com/ExaDev/github-runner/compare/v2.18.3...v2.19.0) (2026-11-02)

### Features

* **cluster:** read a Colima profile's home from its Docker context ([0ef93e2](https://github.com/ExaDev/github-runner/commit/0ef93e23bc968b506496818027409b3002599f4e))

### Bug Fixes

* **cluster:** start a Colima profile in its own home at login ([22e8460](https://github.com/ExaDev/github-runner/commit/22e846069050560d7f117738e1d1a4b66c48982c))

## [2.18.3](https://github.com/ExaDev/github-runner/compare/v2.18.2...v2.18.3) (2026-11-02)

### Bug Fixes

* **macos-host:** install the daemon beside the standalone Tailscale app ([df6a22f](https://github.com/ExaDev/github-runner/commit/df6a22fb46c8c72df0add38892d9b6077bc40fb2))

## [2.18.2](https://github.com/ExaDev/github-runner/compare/v2.18.1...v2.18.2) (2026-11-02)

### Bug Fixes

* **macos-host:** install no daemon beside the standalone Tailscale app ([224418b](https://github.com/ExaDev/github-runner/commit/224418b5194181bdd71edd82ba37feed4cb8055f))

## [2.18.1](https://github.com/ExaDev/github-runner/compare/v2.18.0...v2.18.1) (2026-11-02)

### Bug Fixes

* **cluster:** load br_netfilter in the Colima VM now and at every boot ([777764b](https://github.com/ExaDev/github-runner/commit/777764be6832eb425c6110e25ec424e54e461bc6))

## [2.18.0](https://github.com/ExaDev/github-runner/compare/v2.17.0...v2.18.0) (2026-11-02)

### Features

* **linux-host:** keep an installed Tailscale package current ([bad4e61](https://github.com/ExaDev/github-runner/commit/bad4e61e43b446e1df5200d411f99b7edf060276))
* **macos-host:** keep the Tailscale formula, daemon and app current ([04948c7](https://github.com/ExaDev/github-runner/commit/04948c78f3ef076ca32bb7f3e5a892916a4165fd))

### Documentation

* name the Tailscale update variables in the collection README ([5cf47ee](https://github.com/ExaDev/github-runner/commit/5cf47ee2c1a4ed5c8ea6d6c800439eada62a49fb))

### Tests

* **linux-host:** watch which Tailscale tasks ask for privilege ([087db03](https://github.com/ExaDev/github-runner/commit/087db03f6fb126ad5d3fa788118a3d7c82282713))

## [2.17.0](https://github.com/ExaDev/github-runner/compare/v2.16.0...v2.17.0) (2026-11-02)

### Features

* **host-tools:** set shell environment variables from a mapping ([045e863](https://github.com/ExaDev/github-runner/commit/045e8638af9087cb25dc612b6cfdb884cedeb2f1))
* **host-tools:** write npm and pnpm package-install security settings ([34351bb](https://github.com/ExaDev/github-runner/commit/34351bb693e2bd6864f9904b1178da7f46e5047c))

### Code Refactoring

* **host-tools:** drop a comment filter the npmrc key patterns made redundant ([ef94034](https://github.com/ExaDev/github-runner/commit/ef94034794030ad9ecda2ce31cae0d184d9b7efc))
* **host-tools:** leave removal of the npmrc block to blockinfile's empty block ([e4d7849](https://github.com/ExaDev/github-runner/commit/e4d7849565885a67270aca5b8b71651d5805385e))

## [2.16.0](https://github.com/ExaDev/github-runner/compare/v2.15.0...v2.16.0) (2026-11-02)

### Features

* **macos-host:** keep a Mac awake with its lid closed ([a5f4c85](https://github.com/ExaDev/github-runner/commit/a5f4c85f15b8fa6299350e7e12ae240649eb4d97))
* **macos-host:** read whether sleep is disabled from pmset -g ([aa6eb04](https://github.com/ExaDev/github-runner/commit/aa6eb04b26f781e198f02586512739c666419e57))

## [2.15.0](https://github.com/ExaDev/github-runner/compare/v2.14.0...v2.15.0) (2026-11-02)

### Features

* **cluster:** start a Colima profile that lives in a home of its own ([9b934e6](https://github.com/ExaDev/github-runner/commit/9b934e6afe6fb7476250b974320138943867abcc))

## [2.14.0](https://github.com/ExaDev/github-runner/compare/v2.13.1...v2.14.0) (2026-11-02)

### Features

* **host-tools:** choose the Homebrew prefix, shell lines and mise TOML ([d9e63ad](https://github.com/ExaDev/github-runner/commit/d9e63ad7b69ed569772bcc8215770bf3349abec9))
* **host-tools:** install Homebrew and mise on every fleet host ([b32a1ab](https://github.com/ExaDev/github-runner/commit/b32a1ab07a86fe9e78d56ea8a66e053ed6932da7))

### Bug Fixes

* **bootstrap:** keep an apostrophe out of the jq program's comment ([b745afc](https://github.com/ExaDev/github-runner/commit/b745afc36396a72903538205d46f03aa1cc9c098))

### Tests

* **host-tools:** use a neutral account name in the role's fixtures ([8829dca](https://github.com/ExaDev/github-runner/commit/8829dca13b66c57ea4cc6d7801c26b442e292e36))

## [2.13.1](https://github.com/ExaDev/github-runner/compare/v2.13.0...v2.13.1) (2026-11-01)

### Bug Fixes

* **autoscaler:** fail safe when no Ready node has a memory reading ([cba032d](https://github.com/ExaDev/github-runner/commit/cba032dc570bbbdecb9d3a45c2959701d0ed98c8))

### Documentation

* **cluster:** move the node password volume with the node to a bridged VM ([00f5611](https://github.com/ExaDev/github-runner/commit/00f56116995868df7d6b93c89b2dfbe13f6b240a))

### Tests

* **autoscaler:** cover the guard with stale figures from silent kubelets ([67d546f](https://github.com/ExaDev/github-runner/commit/67d546f027c17972c3f144b5b9b5d047d08f5276))

## [2.13.0](https://github.com/ExaDev/github-runner/compare/v2.12.2...v2.13.0) (2026-11-01)

### Features

* **cluster:** check the host network's preconditions before moving a node ([81c35fc](https://github.com/ExaDev/github-runner/commit/81c35fc63a7b451dfe0f9b12c1fee192d4ea773b))
* **cluster:** let the node container run on the Docker host's network ([90d297f](https://github.com/ExaDev/github-runner/commit/90d297f42a62279143f176e49d0d427e3371e5d9))
* **cluster:** refuse the host network for a native node ([b49f407](https://github.com/ExaDev/github-runner/commit/b49f407cbd803a327ee3b734954e2cbf1a7905af))
* **cluster:** refuse the host network on an engine that runs other containers ([d3ed232](https://github.com/ExaDev/github-runner/commit/d3ed232697718f404b42a08b2c5797bdc299a236))

### Bug Fixes

* **cluster:** keep the network checks from overriding the role's node container template ([bfe8b35](https://github.com/ExaDev/github-runner/commit/bfe8b35e456397dbcf54daa20e24cd6625371d71))

### Documentation

* **cluster:** describe the node network modes and moving a node to a bridged Colima VM ([09c7458](https://github.com/ExaDev/github-runner/commit/09c745845e2052fabe8f551e668998adb09ac051))
* **cluster:** describe what k3s's StartVPN really does with tailscale up ([5c36c92](https://github.com/ExaDev/github-runner/commit/5c36c9217ef25c4fa774358b433fe042ce950628))

### Tests

* **cluster:** move a running node between networks in the host_network scenario ([0fbe097](https://github.com/ExaDev/github-runner/commit/0fbe097db858be3dda9912c6b35830e67be7bd0d))
* **cluster:** read a node's logs and regrade status from its own daemon in host_network ([7ac6c6a](https://github.com/ExaDev/github-runner/commit/7ac6c6aadf9e318e48003fa46d6380268d608eef))
* **cluster:** run nodes on the host network of Docker daemons of their own ([1d2ad37](https://github.com/ExaDev/github-runner/commit/1d2ad377831f37302962cde53bb958ce5f3428f6))
* **cluster:** silence shellcheck on the regrade diagnosis run in the node's own container ([4548eb6](https://github.com/ExaDev/github-runner/commit/4548eb6863df2072e1463765a63eeda6a7b45a8c))
* **mesh:** print the regrade container's log when a scenario fails ([017403a](https://github.com/ExaDev/github-runner/commit/017403aff424765c1f06614cec4e31916e0b5f66))

## [2.12.2](https://github.com/ExaDev/github-runner/compare/v2.12.1...v2.12.2) (2026-11-01)

### Bug Fixes

* **autoscaler:** leave a NotReady node out of the memory check ([2520da4](https://github.com/ExaDev/github-runner/commit/2520da4bb846d21abf1cd6a083b13f93e1c4e0f3))

## [2.12.1](https://github.com/ExaDev/github-runner/compare/v2.12.0...v2.12.1) (2026-11-01)

### Bug Fixes

* **linux-host:** resolve the loaded display manager before stopping it ([4fa28a1](https://github.com/ExaDev/github-runner/commit/4fa28a19cce9140846b80f7024be9a0854684fea))

## [2.12.0](https://github.com/ExaDev/github-runner/compare/v2.11.0...v2.12.0) (2026-11-01)

### Features

* **cluster:** make a native node an agent in the cluster topology ([7e9827a](https://github.com/ExaDev/github-runner/commit/7e9827a6a5146dcf41113218e0a29255d7c43f54))
* **cluster:** run a Linux host's k3s agent natively under systemd ([e25894e](https://github.com/ExaDev/github-runner/commit/e25894e243e8e5de0892124fb21778631d2fd729))
* **linux-host:** add opt-in steps to prepare a dedicated Linux node ([72606af](https://github.com/ExaDev/github-runner/commit/72606af0b852cd6079e62b057ff603b60623e5c8))
* **linux-host:** keep a Linux host awake and its Wi-Fi from power saving ([45019f3](https://github.com/ExaDev/github-runner/commit/45019f3b1f500a80f646b7445349e49eea869997))

### Code Refactoring

* **cluster:** share the API port checks and the cluster version read ([cf0e100](https://github.com/ExaDev/github-runner/commit/cf0e100c247ed9d42bbec2959a9911fa6df9b773))
* **cluster:** share the read timeout and k3s token checks ([89b7f49](https://github.com/ExaDev/github-runner/commit/89b7f495fa3a058111598a9c9b0def4351b65a9d))

### Documentation

* describe native nodes and correct when k3s skips tailscale up ([07df978](https://github.com/ExaDev/github-runner/commit/07df978ad6d07dcfef356361f2c083ce58695da3))

### Tests

* **native:** name the native test host and example host generically ([b424051](https://github.com/ExaDev/github-runner/commit/b42405172a7c7d741487ec91ad337cacb1c18425))

## [2.11.0](https://github.com/ExaDev/github-runner/compare/v2.10.1...v2.11.0) (2026-11-01)

### Features

* **macos-host:** add a role for a Mac's AC power, Tailscale daemon and sudo ([1afb90e](https://github.com/ExaDev/github-runner/commit/1afb90ee8ce8b003ac9f861c5093cc29cf8df260))
* **site:** run the macOS host baseline before the fleet play ([ada0e86](https://github.com/ExaDev/github-runner/commit/ada0e86cfe43b9b87e95bfdd40accb33f07edf80))

### Documentation

* describe the macOS host baseline role ([261235e](https://github.com/ExaDev/github-runner/commit/261235e319766baec98b04b08336d5d22f15ccc3))

### Tests

* **macos-host:** cover the role against stand-ins for pmset, brew, tailscale and sudo ([3203aa0](https://github.com/ExaDev/github-runner/commit/3203aa0f6a7e43befdbc70711f383a731204b45c))
* **macos-host:** skip the sudoers comparison where the machine has no wheel group ([da99c71](https://github.com/ExaDev/github-runner/commit/da99c71a95bb1f17dff6c5a813ead120eab5f4b7))

## [2.10.1](https://github.com/ExaDev/github-runner/compare/v2.10.0...v2.10.1) (2026-10-29)

### Documentation

* add the standard badge row to the README ([d0e8c8b](https://github.com/ExaDev/github-runner/commit/d0e8c8bebb425caad65650a5ffb57daddbdd0b44))

## [2.10.0](https://github.com/ExaDev/github-runner/compare/v2.9.1...v2.10.0) (2026-10-28)

### Features

* **arc:** let a profile keep its runner's work volume in memory ([0e66a66](https://github.com/ExaDev/github-runner/commit/0e66a663485d63f8c0e35eb8b37270606b26119a))

### Bug Fixes

* **arc:** refuse two measured profiles that count the same node ([c65cac9](https://github.com/ExaDev/github-runner/commit/c65cac9ddac791b1103eb2cf8885142fab5d2b70))

## [2.9.1](https://github.com/ExaDev/github-runner/compare/v2.9.0...v2.9.1) (2026-10-27)

### Bug Fixes

* **image:** install lsof and tmux in the runner image ([492552e](https://github.com/ExaDev/github-runner/commit/492552e2c3c88d41d0cf700fd13f82e6be767fe0))

## [2.9.0](https://github.com/ExaDev/github-runner/compare/v2.8.0...v2.9.0) (2026-10-25)

### Features

* **arc:** create a GitHub App for one repository's runners ([0265731](https://github.com/ExaDev/github-runner/commit/0265731cb7a45bfee5bd6fd485fa19bf159b1b0c))
* **arc:** expand a repository-scoped github_runner_arc_orgs entry ([0127083](https://github.com/ExaDev/github-runner/commit/012708395998380ba76c42aa8941b6a62aedb216))
* **arc:** install a repository-scoped entry's scale sets ([81d8b70](https://github.com/ExaDev/github-runner/commit/81d8b70d16575ee571c1f95ad33b5ac467a6ea13))
* **bootstrap:** register a bootstrapped scale set in one repository ([7779a79](https://github.com/ExaDev/github-runner/commit/7779a79a1716f63f98d426f49549616ddb990843))

### Bug Fixes

* **arc:** refuse a derived release name longer than Helm accepts ([4070178](https://github.com/ExaDev/github-runner/commit/40701789033260e8ec2c93701ca2198806a943fa))
* **secrets:** key App private keys read from 1Password by reference ([db3d066](https://github.com/ExaDev/github-runner/commit/db3d066bc980587f49fef161a09fdad16bb6a12f))

### Documentation

* **arc:** describe repository-scoped entries and their App permissions ([ad98406](https://github.com/ExaDev/github-runner/commit/ad984066c3901e4564ce99bd83b0efa3d72962ae))
* **arc:** state that the heartbeat expects repository scale sets too ([389b727](https://github.com/ExaDev/github-runner/commit/389b727a7b7d24cbeacb554b9f85729ef8f8617f))

## [2.8.0](https://github.com/ExaDev/github-runner/compare/v2.7.10...v2.8.0) (2026-10-22)

### Features

* **arc:** copy capability payloads once per node into a capability store ([d35960c](https://github.com/ExaDev/github-runner/commit/d35960cd2369aa7ca8dc81533579e26e7ffb060c))
* **arc:** prune capability store entries no scale set or pod uses ([8da1713](https://github.com/ExaDev/github-runner/commit/8da17133d0a9b8758b4d0723271e76abd2cd7ace))

### Bug Fixes

* **arc:** check the capability store's settings in validation as well as at render ([543e66a](https://github.com/ExaDev/github-runner/commit/543e66a0049fc533261cc33fea1e56b59165298c))
* **arc:** choose the capability store settings inside each filter call ([09ecadd](https://github.com/ExaDev/github-runner/commit/09ecaddaa6d4fba68b3723fe70c8dc86eec65006))
* **arc:** copy a tool or version directory that is a link as the link in the pod's tool cache ([1bb2b62](https://github.com/ExaDev/github-runner/commit/1bb2b6266030029a0d384483c7dbf0b1d369c169))
* **arc:** copy an aliased tool-cache arch directory as the link instead of linking to the store's ([2975f73](https://github.com/ExaDev/github-runner/commit/2975f737d68ff2666bd3e90584032ff7a96d4672))
* **arc:** copy an image shared by two capabilities once into the store ([8b9c129](https://github.com/ExaDev/github-runner/commit/8b9c129c431782afaa79c0efd0c89391adf92400))
* **arc:** flush capability store entries before publishing and rebuild a pod's partial copy on rerun ([5872044](https://github.com/ExaDev/github-runner/commit/5872044bc582647cdd6ab75c7d9c389eba137244))
* **arc:** keep a pod's cached tool trees writable when the capability store is on ([ba28499](https://github.com/ExaDev/github-runner/commit/ba284995ab4324a12792b94180719c0689b111e8))
* **arc:** keep capability store entries a departed profile's pods still use ([6d523ee](https://github.com/ExaDev/github-runner/commit/6d523eef14018857462b6d5931ddeb9657ef5a77))
* **arc:** keep the pruner's capability store grants to the namespaces it reads ([7445765](https://github.com/ExaDev/github-runner/commit/7445765d48185bb6c8a9bc0596f1a1f1ea5c3989))
* **arc:** make a pod's linked tool trees owner-writable whatever mode the store's directories have ([523cf4c](https://github.com/ExaDev/github-runner/commit/523cf4c48f72ce9ae8e57c06d7adca45e375fc14))
* **arc:** merge a system-library entry once when two capabilities share its image ([5da86af](https://github.com/ExaDev/github-runner/commit/5da86afc25b920dc57bda45da910f2e214bcbd7d))
* **arc:** mount only the store entries a pod uses on its runner container ([345c629](https://github.com/ExaDev/github-runner/commit/345c62948415836a12dd8298a2d4b27a9bb2a909))
* **arc:** mount the store's externals entry in a dind native sidecar as well as a dind container ([d7ec22f](https://github.com/ExaDev/github-runner/commit/d7ec22f71f08e4fea43e5b27312fd823a1345880))
* **arc:** name capability store entries for their payload kind as well as the image digest ([a048e89](https://github.com/ExaDev/github-runner/commit/a048e896c508a57d454bb0fecad447dee43791fb))
* **arc:** prepare the capability store before the dind externals copy ([ff82dbd](https://github.com/ExaDev/github-runner/commit/ff82dbd233ad9e65efbda01fbedd1e0e94b39355))
* **arc:** publish a payload whose root is read-only and say why a rename failed ([63bb70e](https://github.com/ExaDev/github-runner/commit/63bb70e119eea3645143fb151cdf6f4a156f0bd1))
* **arc:** refuse a capability whose init container would take a store init container's name ([b4c6a29](https://github.com/ExaDev/github-runner/commit/b4c6a2940ee76b69db10360dcc9cb2b67c4e15b7))
* **arc:** refuse a node cache and capability store that share or contain a directory ([fe8ba4e](https://github.com/ExaDev/github-runner/commit/fe8ba4e655fe871756603beb7b8c7e5058a1c68b))
* **arc:** refuse to start the node cache pruner with a store root and no store namespaces ([9630e65](https://github.com/ExaDev/github-runner/commit/9630e6514806441532f5365de65287611f293a7d))
* **arc:** remove a pod's capability store copy even when it holds read-only directories ([093428a](https://github.com/ExaDev/github-runner/commit/093428a5e73e7e526defb0bc5d4ad6a0bf89c6de))
* **arc:** replace a read-only completeness marker when the tool cache is linked again ([99742c4](https://github.com/ExaDev/github-runner/commit/99742c4ce89a49f32d2bfb65a5b338dd8c0c6a33))
* **arc:** validate the node label key when a node cache or the store needs the pruner ([44ac928](https://github.com/ExaDev/github-runner/commit/44ac9286e4a1199fca7fb2e03f6e16bbe8db68f6))

### Code Refactoring

* **arc:** stop registering the capability store key function as a filter no task uses ([55453d4](https://github.com/ExaDev/github-runner/commit/55453d4b9b966741553365a7d2af3c9058f045f1))

### Documentation

* **arc:** declare the capability store's profile key and settings in the argument specification ([ef229ca](https://github.com/ExaDev/github-runner/commit/ef229cad75d9fdb162452903459395ac6bb65b47))
* **arc:** describe the kind test in its own section and its store case in the store section ([709c1df](https://github.com/ExaDev/github-runner/commit/709c1df5ba0640a0dbc83998fbe049c78b64e200))
* **arc:** limit the store's dind externals copy to values that write the sidecar out ([fe8420f](https://github.com/ExaDev/github-runner/commit/fe8420f89343ff3604dbc77c7a5caefcd1b0b454))
* **arc:** list exactly the applets the capability store image's scripts use ([126ec04](https://github.com/ExaDev/github-runner/commit/126ec0423ef534f405db417279519b8e4594694e))
* **arc:** name the init containers that write to the store and the one that only reads it ([af05fa7](https://github.com/ExaDev/github-runner/commit/af05fa73a85dd4a9ffc79e7d21bea8b286bfcfe4))
* **arc:** state chmod in the capability image and store image contracts ([60bb6d3](https://github.com/ExaDev/github-runner/commit/60bb6d3b1518939f29a79b4e30869d0131b058bf))
* **arc:** state that a store switched off fleet-wide keeps its entries for the operator to delete ([eccceb6](https://github.com/ExaDev/github-runner/commit/eccceb6edac87cf2f5fe0840773db89feff896b8))
* **arc:** state that the store's flush before publishing is host-wide and why that is accepted ([03e3997](https://github.com/ExaDev/github-runner/commit/03e3997ba4ba572c210062e0cc062eebaf0e372c))
* **arc:** state the capability store's copy cost on a cold node and its disk footprint exactly ([d6fce81](https://github.com/ExaDev/github-runner/commit/d6fce8160057e8d2a6afa2532bbca563c55ea543))
* **arc:** state the store's copy container, first-wave copying and burst nodes as the code has them ([bd1746d](https://github.com/ExaDev/github-runner/commit/bd1746d829edd7561a79a9ec83d26287e807d905))
* **arc:** state the store's pruner, grants and dind limit as the code has them ([32a0341](https://github.com/ExaDev/github-runner/commit/32a0341475d31a10d0416f68e058c84d3eaf033a))
* **tool-images:** list chmod among the applets the init containers run from busybox ([e610f49](https://github.com/ExaDev/github-runner/commit/e610f49087e697dd310c790dc11b25d66a633293))

### Tests

* **arc:** build the pruner image from the repository root ([0dcb312](https://github.com/ExaDev/github-runner/commit/0dcb312ece43d2400cbca90f23166ba7f08949ff))
* **arc:** count lines in the capabilities test without relying on wc's padding ([ce282d0](https://github.com/ExaDev/github-runner/commit/ce282d0c7f05f61bc14132c12eb2077998c865b7))
* **arc:** cover a tool alias that sorts before its target in the tool-cache link script ([824bc07](https://github.com/ExaDev/github-runner/commit/824bc070cba2a50e9e7f1a9198eaf2dfc92ac50d))
* **arc:** fail the log wait only when the pod has ended ([1482d67](https://github.com/ExaDev/github-runner/commit/1482d67f052e09334a5d1a000ff471bcfb804b74))
* **arc:** name the pruner test's store entries as the role does ([032fab6](https://github.com/ExaDev/github-runner/commit/032fab6dadbfcb500b011a755f22a54874ae9ff7))
* **arc:** run two capability store pods and the pruner against real mounts in kind ([53e3072](https://github.com/ExaDev/github-runner/commit/53e30729197523a4d1725760a65b8f8ff34f5e6a))

## [2.7.10](https://github.com/ExaDev/github-runner/compare/v2.7.9...v2.7.10) (2026-10-22)

### Tests

* **mesh:** wait for what a step needs before the regrade scenario takes it ([e052424](https://github.com/ExaDev/github-runner/commit/e052424809f2f326f412ba18c3f9896eda81f0be))

## [2.7.9](https://github.com/ExaDev/github-runner/compare/v2.7.8...v2.7.9) (2026-10-21)

### Tests

* **mesh:** check a server stepped down to etcd-only gives the Lease back ([d976df7](https://github.com/ExaDev/github-runner/commit/d976df767612daa1f0ff9f1e4dbaac3fbeb51bec))

## [2.7.8](https://github.com/ExaDev/github-runner/compare/v2.7.7...v2.7.8) (2026-10-21)

### Bug Fixes

* **arc:** check orgs per cluster and refuse a scale set registered from two clusters ([26230fe](https://github.com/ExaDev/github-runner/commit/26230fe055f910775d6112fd1d23215381ff71eb)), closes [#130](https://github.com/ExaDev/github-runner/issues/130)
* **arc:** name every scale set after its release whatever a values file says ([73cde13](https://github.com/ExaDev/github-runner/commit/73cde13d5ffb69c49862d8a2c4c8b6c60bd92803))

## [2.7.7](https://github.com/ExaDev/github-runner/compare/v2.7.6...v2.7.7) (2026-10-21)

### Bug Fixes

* **cluster:** write the kubeconfig with a permission mode, not the API port ([f841b5d](https://github.com/ExaDev/github-runner/commit/f841b5d6135d33eae527dcd0d515aab9d11c8d45))

## [2.7.6](https://github.com/ExaDev/github-runner/compare/v2.7.5...v2.7.6) (2026-10-21)

### Tests

* **cluster:** stop two recreate tests assuming which server takes the first turn ([fe5065d](https://github.com/ExaDev/github-runner/commit/fe5065d7374c070fa4b4d17dc7d2d6f9a015f656))

## [2.7.5](https://github.com/ExaDev/github-runner/compare/v2.7.4...v2.7.5) (2026-10-20)

### Bug Fixes

* **autoscaler:** count a runner pod with no metrics yet at its limit, keep a slot per set ([01d41fd](https://github.com/ExaDev/github-runner/commit/01d41fd6f1196774cb21ac5f22f13279b010a833)), closes [#134](https://github.com/ExaDev/github-runner/issues/134)

### Documentation

* **autoscaler:** describe unmeasured runner pods and the one-slot minimum ([082124d](https://github.com/ExaDev/github-runner/commit/082124d0b27ed40a7e31e1ad34b2d6dcb9205381)), closes [#134](https://github.com/ExaDev/github-runner/issues/134)

### Tests

* **autoscaler:** show a runner pod with no metrics on a real cluster ([ca182c0](https://github.com/ExaDev/github-runner/commit/ca182c04008e0183923d54f1aea8f527571b9b98)), closes [#134](https://github.com/ExaDev/github-runner/issues/134)

## [2.7.4](https://github.com/ExaDev/github-runner/compare/v2.7.3...v2.7.4) (2026-10-20)

### Bug Fixes

* **cluster:** leave a level someone else changed for the cooldown ([8f9257e](https://github.com/ExaDev/github-runner/commit/8f9257eba71599db3d41516977a47e46c22f5d89))

### Tests

* **mesh:** count only a known reduced level as a server having stepped ([9c3d075](https://github.com/ExaDev/github-runner/commit/9c3d0756b10880711dc79bff463adae76ffdc555))
* **mesh:** print what regrading recorded for each node when a scenario fails ([458a474](https://github.com/ExaDev/github-runner/commit/458a474236720ab8f16404e8d2614fa74ea43dc1))
* **mesh:** wait for a level to read instead of asserting one read ([6bef0c6](https://github.com/ExaDev/github-runner/commit/6bef0c6d0d24b8b578f1b1e5f1e51525cfbeaa45))

## [2.7.3](https://github.com/ExaDev/github-runner/compare/v2.7.2...v2.7.3) (2026-10-20)

### Bug Fixes

* **release:** list every conventional commit type in the release notes ([99e6a6d](https://github.com/ExaDev/github-runner/commit/99e6a6dad0112bade113e5ec1d9a560f814ef5d5))

### Documentation

* **changelog:** backfill the commits earlier notes left out ([69b855d](https://github.com/ExaDev/github-runner/commit/69b855d32ad1a087b4b476b815381080f8cc87a8))

## [2.7.2](https://github.com/ExaDev/github-runner/compare/v2.7.1...v2.7.2) (2026-10-20)

### Documentation

* **autoscaler:** say why a runner pod's CPU request was not halved ([c0475c7](https://github.com/ExaDev/github-runner/commit/c0475c7f8cce7b60b3f97db0176cc9bd82c5e9f6))

## [2.7.1](https://github.com/ExaDev/github-runner/compare/v2.7.0...v2.7.1) (2026-10-20)

### Bug Fixes

* **cluster:** run the join wait from the image's filesystem ([e8d0607](https://github.com/ExaDev/github-runner/commit/e8d0607760f609b7a9db0eb55dba9441d54f2749)), closes [#116](https://github.com/ExaDev/github-runner/issues/116)

### Tests

* **mesh:** read a joining server's whole log for the wait's line ([105eb45](https://github.com/ExaDev/github-runner/commit/105eb45e520283bf9c248bb77e78b3c1c8d7ce5c))

## [2.7.0](https://github.com/ExaDev/github-runner/compare/v2.6.1...v2.7.0) (2026-10-20)

### Features

* **arc:** grant the autoscaler its ceiling read and make the ceiling a bound ([11e99e4](https://github.com/ExaDev/github-runner/commit/11e99e42187fb01c67c2189dcbd6f8f56703a105)), closes [#120](https://github.com/ExaDev/github-runner/issues/120)
* **autoscaler:** work the ceiling out from the nodes every poll ([5eaff58](https://github.com/ExaDev/github-runner/commit/5eaff58e9d55a9035bd906a6d6aa31a3c817110d)), closes [#120](https://github.com/ExaDev/github-runner/issues/120)

### Tests

* **autoscaler:** run the ceiling on a real cluster as its own service account ([4541601](https://github.com/ExaDev/github-runner/commit/454160137a54042906c8b2981df136c4e5683ed2)), closes [#120](https://github.com/ExaDev/github-runner/issues/120)

## [2.6.1](https://github.com/ExaDev/github-runner/compare/v2.6.0...v2.6.1) (2026-10-20)

### Bug Fixes

* **cluster:** report a first run's Compose start under --check ([e9bf55c](https://github.com/ExaDev/github-runner/commit/e9bf55c96ee03c45a8d987523abd396c465aa0c9)), closes [#122](https://github.com/ExaDev/github-runner/issues/122)

### Tests

* **mesh:** keep a stepped-down server at its level through a restart and a recreate ([a5b53d5](https://github.com/ExaDev/github-runner/commit/a5b53d53109cbd1c2ac7eeefef1bc7b5ec18f341))

## [2.6.0](https://github.com/ExaDev/github-runner/compare/v2.5.0...v2.6.0) (2026-10-20)

### Features

* **cluster:** apply regrade levels to a Docker node ([8284a4d](https://github.com/ExaDev/github-runner/commit/8284a4d081417ec42efd3f75003a13e7b6ca4021))
* **cluster:** let the cluster role run the regrade service ([ce4ff38](https://github.com/ExaDev/github-runner/commit/ce4ff38644c64a54237b9f9830fe4ef03bf226f8))
* **cluster:** let the regrade core step a server back up by itself ([a45e7fb](https://github.com/ExaDev/github-runner/commit/a45e7fb3d1d5d25c504cdcc21e7eb81ae17534f8))
* **cluster:** ship the platform-neutral regrade core and its tests ([7db7948](https://github.com/ExaDev/github-runner/commit/7db7948e74491c4df793efec5b7bfe2026a72157))
* **cluster:** stop the regrade service on a kernel without memory pressure ([acf2c7c](https://github.com/ExaDev/github-runner/commit/acf2c7cb9729d2c014098da24c5260f9ce623c87))
* **heartbeat:** publish a stepped-down server's level and spare it from the alert ([d69f7c7](https://github.com/ExaDev/github-runner/commit/d69f7c782505d735ad1cc87599e9eb72c69f49e7))

### Documentation

* **cluster:** name the Compose profile in the regrade service's commands ([bc34378](https://github.com/ExaDev/github-runner/commit/bc34378eb6fee1e9da75627bdf975511a419da77))

### Tests

* **cluster:** check the version arguments only of services built from the k3s context ([058480d](https://github.com/ExaDev/github-runner/commit/058480db14977f5750fe79e9546d187705fb2206))
* **cluster:** give the instance entrypoint harness the regrade flags ([6b6c2fd](https://github.com/ExaDev/github-runner/commit/6b6c2fd0a12f00e3166856da35cf84262dca2ece))
* **cluster:** give the regrade entrypoint harness the API port flag ([7f25f47](https://github.com/ExaDev/github-runner/commit/7f25f4755f1f6af4d340d2f5b195f0c880a7d114))
* **cluster:** order the regrade service after the serialised server start ([41d4940](https://github.com/ExaDev/github-runner/commit/41d49405de805828ff1bbe79b5bd558581023fd3))
* **mesh:** step a server down and back up through the regrade service ([80b65bf](https://github.com/ExaDev/github-runner/commit/80b65bfaba7e9eaafc98f1a6f2f08e7543af854e))
* **mesh:** stop the watcher by pid and judge a stepped-down rerun by the recap ([09b80a9](https://github.com/ExaDev/github-runner/commit/09b80a96a153516a19088a08dc60384eca3c18e4))
* **mesh:** wait for the refusal that names the stepped-down server ([0454e95](https://github.com/ExaDev/github-runner/commit/0454e9565480763a7709c2bae39fd2a0bab479c8))
* **regrade:** allow the indirectly called functions older shellcheck reports as unreachable ([44d3711](https://github.com/ExaDev/github-runner/commit/44d3711da7c25006a9c31c14251e633cc17f7966))

## [2.5.0](https://github.com/ExaDev/github-runner/compare/v2.4.0...v2.5.0) (2026-10-20)

### Features

* **cluster:** run a second cluster beside the first on the same Docker hosts ([2c103a9](https://github.com/ExaDev/github-runner/commit/2c103a9cc78810949202de5f04d6d689937aa006)), closes [#113](https://github.com/ExaDev/github-runner/issues/113)

### Bug Fixes

* **cluster:** describe a new Tailscale join key in characters the API accepts ([a6d2bee](https://github.com/ExaDev/github-runner/commit/a6d2bee73a15578a554a666e047b3837c04ea74e)), closes [#118](https://github.com/ExaDev/github-runner/issues/118)
* **cluster:** wait for the join host after k3s's own tailscale up ([6fae111](https://github.com/ExaDev/github-runner/commit/6fae111180da549e0d4f42b8cf10024acc964c39)), closes [#116](https://github.com/ExaDev/github-runner/issues/116)

### Tests

* **cluster:** give the etcd timing tests' entrypoint harness the API port flag ([7e6c245](https://github.com/ExaDev/github-runner/commit/7e6c245253e04c14baa63fa373e2fc05a2aeedeb))
* **mesh:** name each test node's container through the role's variable ([272cc6c](https://github.com/ExaDev/github-runner/commit/272cc6ca7894f7d444794f7a2d099bd98fcb0234))

## [2.4.0](https://github.com/ExaDev/github-runner/compare/v2.3.0...v2.4.0) (2026-10-20)

### Features

* **arc:** delete no node unless three Ready etcd members would remain ([bcfe065](https://github.com/ExaDev/github-runner/commit/bcfe0652d1cb856b3fed05ea324f372970ca1018))
* **arc:** let the node recovery watcher delete a labelled node that stayed Unknown ([80fa540](https://github.com/ExaDev/github-runner/commit/80fa540f516487147809daeda5d2de972d9d8675))

### Bug Fixes

* **arc:** confine the node-deleting watcher pod to control-plane nodes ([3d57b9e](https://github.com/ExaDev/github-runner/commit/3d57b9edc05d513977377ac8bf965f2a0f2e39fd))
* **arc:** default the prune label to the fleet's node label domain ([f15e146](https://github.com/ExaDev/github-runner/commit/f15e1469f325c77f7d9577e1e9f5689e1e60819a))

### Tests

* **arc:** keep the removable worker second so kind names it as the test expects ([282c05d](https://github.com/ExaDev/github-runner/commit/282c05d9b7dd52e1936982f89141ad9ed3ede4ae))
* **arc:** prune a stopped, labelled worker in the node recovery kind test ([17d70dd](https://github.com/ExaDev/github-runner/commit/17d70dda28535c26255a470baaa39525634c6bb9))
* **arc:** read each watcher pod's log on its own ([3de565d](https://github.com/ExaDev/github-runner/commit/3de565d5149ad6c44299b3b039261e4c8bb42c3a))
* **arc:** read the prune log from every watcher pod after the rollout ([364dfef](https://github.com/ExaDev/github-runner/commit/364dfefb9f3ea3de91a6441c2279b255233d6075))
* **arc:** wait for the prune threshold before expecting the voters refusal ([5463601](https://github.com/ExaDev/github-runner/commit/5463601791c8ecc7fe8e1b20e49fcc3ab5d2860b))

## [2.3.0](https://github.com/ExaDev/github-runner/compare/v2.2.0...v2.3.0) (2026-10-20)

### Features

* **cluster:** keep a node's password in a volume across container recreation ([e64284e](https://github.com/ExaDev/github-runner/commit/e64284eed1804c8cc64d8e54d836415659ad8bd0))
* **cluster:** recreate servers one at a time and only while the others are Ready ([c2f356d](https://github.com/ExaDev/github-runner/commit/c2f356d854229f506f0ee3b6812a68e02e4e2522))

### Bug Fixes

* **cluster:** wait for the recreated server heartbeat and relax the check before anything joined ([46cf254](https://github.com/ExaDev/github-runner/commit/46cf25437295cfa28b458059965d886af891b2b5))

### Documentation

* **cluster:** describe the heartbeat wait and the bring-up exception ([d1d7fbe](https://github.com/ExaDev/github-runner/commit/d1d7fbedb26f708b793961d7f066d2e4535ab7d8))
* **cluster:** document the node password volume and the servers' turns ([1c5a445](https://github.com/ExaDev/github-runner/commit/1c5a4454ad8b0e1583f639c3cc858984f5c9e650))

### Tests

* **cluster:** count a server's turn as its Compose start in the end-check order ([e43c851](https://github.com/ExaDev/github-runner/commit/e43c851470f1adbe4a7788d7168d430c2ef27d7b))
* **mesh:** recreate a joined server and check it keeps its node password ([c1e169d](https://github.com/ExaDev/github-runner/commit/c1e169df7d6b70a7316d0ed743b711da5714c2c5))
* **mesh:** recreate the joined server after the scenario's other steps ([23e3ed9](https://github.com/ExaDev/github-runner/commit/23e3ed97ce7f45301f0519e3a2665a0293cbc5e2))
* **mesh:** reuse the restart test's echo pod helper ([684b763](https://github.com/ExaDev/github-runner/commit/684b763c3e82e01b507ec8e94491630a77b7d714))
* **mesh:** wait for the recreated node's echo pod before checking the mesh ([a060aa7](https://github.com/ExaDev/github-runner/commit/a060aa7d2a3965a7a686e95f26bcc1a59e156f68))

### Continuous Integration

* run the unit tests in shards of their own job ([95d6657](https://github.com/ExaDev/github-runner/commit/95d6657ecfc805b120f9c4dc5c22124f0ab050e6))

## [2.2.0](https://github.com/ExaDev/github-runner/compare/v2.1.0...v2.2.0) (2026-10-20)

### Features

* **cluster:** make etcd's heartbeat and election timeouts configurable ([0811f20](https://github.com/ExaDev/github-runner/commit/0811f20f61bf98eba9dbb50834c2b2fc20d8892d))

### Documentation

* **cluster:** document the etcd timing settings ([2c05e63](https://github.com/ExaDev/github-runner/commit/2c05e6399a727798a2e4a0add6b8eac002caf1b2))

### Tests

* **mesh:** restart an initialised etcd datastore with the timing set ([0b37335](https://github.com/ExaDev/github-runner/commit/0b3733579aa3dbbc07c58c338fb429a77ee83d81))
* **mesh:** wait for the restarted server's pod to restart before probing ([3e0221e](https://github.com/ExaDev/github-runner/commit/3e0221ecdd7851413024f15d8a6fec0872335fb8))

## [2.1.0](https://github.com/ExaDev/github-runner/compare/v2.0.1...v2.1.0) (2026-10-20)

### Features

* **cluster:** derive the container runtime from the Docker context ([a6b4bf8](https://github.com/ExaDev/github-runner/commit/a6b4bf8390926f1a643572a945885a217393c937))
* **cluster:** start Colima at login on macOS hosts and check the runtime ([a9dd023](https://github.com/ExaDev/github-runner/commit/a9dd023ada8a1d53b120734654324c0277797d4a))
* **examples:** add a scheduled workflow that runs fleet-alert.sh off the fleet ([5a28c7f](https://github.com/ExaDev/github-runner/commit/5a28c7f285d4f43b6e13a7acb038c293705f2bc6))
* **heartbeat:** add fleet-alert.sh to announce a fleet that has been down ([9324f94](https://github.com/ExaDev/github-runner/commit/9324f94c68129f956b27f242bb63bdebfd77d980))
* **heartbeat:** publish not-Ready nodes and when each problem began ([36eae9b](https://github.com/ExaDev/github-runner/commit/36eae9bf76fa87d00cc92002af29d7ec7eca2a32))

### Bug Fixes

* **cluster:** read the host's operating system instead of assuming gathered facts ([e7a3d83](https://github.com/ExaDev/github-runner/commit/e7a3d8300727879de54e718db7cc6610e83bb67a))
* **heartbeat:** judge a node Ready by its Ready condition ([276bee6](https://github.com/ExaDev/github-runner/commit/276bee6f3b15d30b1faf715934212958ea9033b7))

### Documentation

* **heartbeat:** document the fleet-down notification and where it must run ([bb35601](https://github.com/ExaDev/github-runner/commit/bb356013818873a50b996eaa98037f9715140f9c))

## [2.0.1](https://github.com/ExaDev/github-runner/compare/v2.0.0...v2.0.1) (2026-10-19)

### Bug Fixes

* **arc:** render helm diff through an upgrade dry run in the role's helm tasks ([2c7cc5e](https://github.com/ExaDev/github-runner/commit/2c7cc5e5581cd75c3485402634edb68f4d2a14e6))

## [2.0.0](https://github.com/ExaDev/github-runner/compare/v1.31.4...v2.0.0) (2026-10-18)

### ⚠ BREAKING CHANGES

* **cluster:** a github_runner_cluster_dir or github_runner_cluster_compose_files
path with a colon in it is refused, since COMPOSE_FILE separates paths with colons.
Move the file or directory to a path without one.
* **cluster:** a cluster that runs a newer k3s than the version the role is
given, such as one built from latest before the pins, is refused until
github_runner_cluster_k3s_version names the tag it runs. A deliberate downgrade,
a cluster being replaced or one that cannot be read needs
-e github_runner_cluster_allow_k3s_version_jump=true for that run.
* **cluster:** latest is no longer accepted for github_runner_cluster_k3s_version
or K3S_VERSION in .env.bootstrap. Set the rancher/k3s tag the cluster runs
(k3s --version in a node's container, with + written as -), once for the whole
group, or leave it unset for the default; set github_runner_cluster_tailscale_version
if the nodes run another Tailscale. The next run rewrites each node's .env and
recreates nothing.

### Features

* **cluster:** name the node's Compose files and project in its .env ([88f7e9c](https://github.com/ExaDev/github-runner/commit/88f7e9cfe31087463bd90cb91cbb401f8948817b))
* **cluster:** pin the k3s and tailscale images every node is built from ([1a37eac](https://github.com/ExaDev/github-runner/commit/1a37eac273b81685b6b7adf214a3c8c3ee0577c4))
* **cluster:** refuse a k3s version outside the upgrade path from what runs ([cc7255c](https://github.com/ExaDev/github-runner/commit/cc7255cb471277914fe8fc1ba946a46c27bf1c88))

### Documentation

* **cluster:** document the version pins, their checks and an upgrade ([d70a5ad](https://github.com/ExaDev/github-runner/commit/d70a5ad7a5315b6fe727689a17ebb7f7f34a1379))

### Tests

* **bootstrap:** check bootstrap.sh leaves unset image versions to the role ([04350ce](https://github.com/ExaDev/github-runner/commit/04350ce6925c8ecd4400a4e3b5cd1239037574b7))
* **renewal:** suspend the renewer's CronJob while the test runs its Jobs ([adca1e1](https://github.com/ExaDev/github-runner/commit/adca1e1fddfe698a9b10c0eb502cfefb3d4f678b))

### Continuous Integration

* run the unit tests' playbooks with the ansible-core their filters import ([381db70](https://github.com/ExaDev/github-runner/commit/381db707b4f2b35a2e7b49ef22c51966fbc3a431))

## [1.31.4](https://github.com/ExaDev/github-runner/compare/v1.31.3...v1.31.4) (2026-10-18)

### Documentation

* **github-runner-arc:** name the pnpm store with a variable pnpm does not read ([96afd9c](https://github.com/ExaDev/github-runner/commit/96afd9ccc818df4c9d90c4192e3ed4bc6388e971))
* **github-runner-arc:** read the pnpm store variable in the install step's shell ([74970f4](https://github.com/ExaDev/github-runner/commit/74970f4dfb0d737920e760e68930837684e6b7a6))

## [1.31.3](https://github.com/ExaDev/github-runner/compare/v1.31.2...v1.31.3) (2026-10-15)

### Documentation

* **github-runner-arc:** drop a private repository reference from the burst-node note ([c2f4400](https://github.com/ExaDev/github-runner/commit/c2f440053170652671b359a4432a06edc73070f3))

## [1.31.2](https://github.com/ExaDev/github-runner/compare/v1.31.1...v1.31.2) (2026-10-15)

### Bug Fixes

* **arc:** drop FOWNER from the node-cache init container and document its capabilities ([e641d8f](https://github.com/ExaDev/github-runner/commit/e641d8ff2953ec8f419a3760d5d890a5011a9752))
* **arc:** keep DAC_OVERRIDE and FOWNER on the node-cache init container ([320c3e5](https://github.com/ExaDev/github-runner/commit/320c3e532764b960c7cf4d171c3f1326ce31e494))

### Tests

* **arc:** fail the node-cache step on any assertion and explain the single init container ([7f718fd](https://github.com/ExaDev/github-runner/commit/7f718fd1cc958b0a06c220f4f2f564bde2def4a1))
* **arc:** print the seeded pod's end marker from the step ([1778f86](https://github.com/ExaDev/github-runner/commit/1778f8692cecdff4d2273855a8acf4ba06e7ef5e))
* **arc:** run a node-cache capability's init container in kind under a non-root pod context ([b8c69ce](https://github.com/ExaDev/github-runner/commit/b8c69cedd4e989b206b6cd9e84a4d548b4ff9afa))
* **arc:** show every container's log when the capabilities test pod fails before its step ([7db8a42](https://github.com/ExaDev/github-runner/commit/7db8a42cc61205bcdde11ba91bf32ed80f1dd471))
* **arc:** start a node-cache pod on a directory the runner user already owns ([07f7ad6](https://github.com/ExaDev/github-runner/commit/07f7ad6303b35614e58381f33d4ab45373c7a318))

## [1.31.1](https://github.com/ExaDev/github-runner/compare/v1.31.0...v1.31.1) (2026-10-15)

### Bug Fixes

* **arc:** bound the pruner's numeric settings so its arithmetic cannot wrap, in the role too ([e7d4e1f](https://github.com/ExaDev/github-runner/commit/e7d4e1f445ae25cd49cd9a4236c1575f892cc27d))
* **arc:** build node cache paths from one canonical root and report what the pruner could not do ([d44aba0](https://github.com/ExaDev/github-runner/commit/d44aba02388a36f79459257d1a47caf8b7cde63d))
* **arc:** empty a node cache atomically, drain a node past its hard limit, and narrow the pruner ([886b4b4](https://github.com/ExaDev/github-runner/commit/886b4b4125df68685cb08c02db9a95ef59ae6aad))
* **arc:** keep a departed profile's pod access while the pruner runs, and match only the role's own ([7439708](https://github.com/ExaDev/github-runner/commit/74397080b149b2d8123010f819a09de170969329))
* **arc:** refuse a pruner start with an invalid limit, and name the cause when a final list fails ([8d53e99](https://github.com/ExaDev/github-runner/commit/8d53e9931b5c1fc3bda7b597f53d2422aa990e72))
* **arc:** remove only the cluster role 1.31.0 made, report why rmdir failed, and guard empty arrays ([ad1edc3](https://github.com/ExaDev/github-runner/commit/ad1edc31b6383bd324910219b70f4bbb16bf5fbd))
* **arc:** report a busy node cache over its hard limit instead of cordoning, and gate each rename ([0c4e3fc](https://github.com/ExaDev/github-runner/commit/0c4e3fca03eba1d6308df8ec20d92c29a0e515ef))
* **arc:** tell a refused pod list from a failed one, and build images from the release tag ([6ad1ea4](https://github.com/ExaDev/github-runner/commit/6ad1ea4235101e7305b8d6a388ad9530fe8b6fc5))
* **arc:** treat the 1.31.0 cluster role and binding together, and say what the cleanup needs ([949ebb2](https://github.com/ExaDev/github-runner/commit/949ebb2fb09cd7e2b97b1e4d01c458b7a009f201))

### Documentation

* **arc:** reword the 1.31.0 cleanup note, and tidy the new tests' style findings ([394d74b](https://github.com/ExaDev/github-runner/commit/394d74b8670b31ffc01188dd7aee11317c4e8eab))
* **arc:** say that burst nodes are not pruned, and drop a duplicate comment ([814f9a5](https://github.com/ExaDev/github-runner/commit/814f9a5c5e4511c03c654ac8271d783e8c5f2c7b))

## [1.31.0](https://github.com/ExaDev/github-runner/compare/v1.30.1...v1.31.0) (2026-10-14)

### Features

* **arc:** add a node-cache capability that shares a node directory between a profile's pods ([39c55dc](https://github.com/ExaDev/github-runner/commit/39c55dc0e095d0d0d64c1d6f7918ff12434f402e))

## [1.30.1](https://github.com/ExaDev/github-runner/compare/v1.30.0...v1.30.1) (2026-10-14)

### Bug Fixes

* **arc:** leave the runners a pod capacity bounds out of the safety margin ([ce759b1](https://github.com/ExaDev/github-runner/commit/ce759b178eaa92df6f018d642d045129fcd0cf6b))

## [1.30.0](https://github.com/ExaDev/github-runner/compare/v1.29.0...v1.30.0) (2026-10-14)

### Features

* **arc:** bound each node's measured runners by its pod capacity ([ccf41b4](https://github.com/ExaDev/github-runner/commit/ccf41b40110cdf0352d08a3b065805a2bfba17f2))

## [1.29.0](https://github.com/ExaDev/github-runner/compare/v1.28.0...v1.29.0) (2026-10-14)

### Features

* **autoscaler:** lower maxRunners while a node's own I/O or cpu pressure is high ([2f872ba](https://github.com/ExaDev/github-runner/commit/2f872baf2d058d16faf62052a5457ea432e64f56)), closes [#82](https://github.com/ExaDev/github-runner/issues/82)

## [1.28.0](https://github.com/ExaDev/github-runner/compare/v1.27.0...v1.28.0) (2026-10-14)

### Features

* **arc:** run the controller and listeners under the platform priority class when asked ([c90738f](https://github.com/ExaDev/github-runner/commit/c90738f295e9958fc6edd117bf84de731878f95b)), closes [#84](https://github.com/ExaDev/github-runner/issues/84)

## [1.27.0](https://github.com/ExaDev/github-runner/compare/v1.26.4...v1.27.0) (2026-10-14)

### Features

* **arc:** let a profile name tolerations, and count the nodes they let its pods use ([1bacb38](https://github.com/ExaDev/github-runner/commit/1bacb38c62dcf2dfacacb94c699a8ddad03e8fbe))

## [1.26.4](https://github.com/ExaDev/github-runner/compare/v1.26.3...v1.26.4) (2026-10-13)

### Bug Fixes

* **arc:** force field conflicts when Helm 4 upgrades the controller and scale sets ([1aaa0f8](https://github.com/ExaDev/github-runner/commit/1aaa0f8043174a6e40ede31b9eb7fe6371995c0b))
* **arc:** pass neither server-side option to the helm module on Helm 3 ([6ebef08](https://github.com/ExaDev/github-runner/commit/6ebef080122a2ff0a7eeb1c53757ccbfbda58afc))
* **ci:** install the lowest kubernetes.core even when it is also the newest ([3a424fc](https://github.com/ExaDev/github-runner/commit/3a424fc263fda1ae878fcf605fc13fb5bd4d7541))

### Documentation

* **arc:** say which server-side option the helm module refuses on Helm 3 ([ea6b69a](https://github.com/ExaDev/github-runner/commit/ea6b69a64254507c1863ad97271c51a55de178ab))

### Tests

* **arc:** read the kubernetes.core floor in one place and report a wrong one once ([fb95bf8](https://github.com/ExaDev/github-runner/commit/fb95bf82aae90636ae804632f288aee910379934))
* **arc:** run the Helm apply phases with the lowest accepted kubernetes.core too ([fabca3d](https://github.com/ExaDev/github-runner/commit/fabca3db9facc65f3c12f6835910c2e7131f789e))
* **arc:** run the role's scale-set helm task with Helm 3 and Helm 4 in kind ([3f1058b](https://github.com/ExaDev/github-runner/commit/3f1058bcc4b0aa831f65e92e46b0cca7957a6d1f))

### Continuous Integration

* pin the Helm archive digests the Helm apply workflow checks ([a1ac5a1](https://github.com/ExaDev/github-runner/commit/a1ac5a14fccfa02262541f7d63b5e220653f9b93))

## [1.26.3](https://github.com/ExaDev/github-runner/compare/v1.26.2...v1.26.3) (2026-10-13)

### Bug Fixes

* **autoscaler:** keep kubectl's error when reading node metrics fails ([96b0fb6](https://github.com/ExaDev/github-runner/commit/96b0fb6016159d3c106a431cd75b1a324b831aad))
* **autoscaler:** read memory pressure only from the nodes runner pods may use ([583aa42](https://github.com/ExaDev/github-runner/commit/583aa420d91b8730ace4eb221ea3c505ef8b0312))

### Documentation

* **autoscaler:** describe when kubectl reports the metrics API as unavailable ([afb6813](https://github.com/ExaDev/github-runner/commit/afb68134fce0a3494c2745e4dab8c68caab0294a))
* **autoscaler:** name each error kubectl top nodes can fail with ([da2901a](https://github.com/ExaDev/github-runner/commit/da2901a93e6b87c5e75c52c92c28e9ee4bd7964c))

### Tests

* **autoscaler:** fail safe when a node inside the selector reports no metrics ([145320d](https://github.com/ExaDev/github-runner/commit/145320d04464443b895e4cf45887b35cc0cb85ac))

## [1.26.2](https://github.com/ExaDev/github-runner/compare/v1.26.1...v1.26.2) (2026-10-09)

### Bug Fixes

* **arc:** stop the registry cache install loop resolving the container resources setting ([eb1c865](https://github.com/ExaDev/github-runner/commit/eb1c865a74eaa8bf7341f96e42b2075bf3d284de)), closes [#71](https://github.com/ExaDev/github-runner/issues/71)

## [1.26.1](https://github.com/ExaDev/github-runner/compare/v1.26.0...v1.26.1) (2026-10-08)

### Bug Fixes

* **arc:** keep the sysroot's pkg-config files visible after actions/setup-python ([779c361](https://github.com/ExaDev/github-runner/commit/779c3615d28256eda019b36073f487c70149ad4a))

## [1.26.0](https://github.com/ExaDev/github-runner/compare/v1.25.0...v1.26.0) (2026-10-08)

### Features

* **arc:** add a runner reaper pass for runners that outlive their job ([f66a9c5](https://github.com/ExaDev/github-runner/commit/f66a9c56d6852a001473e7352c228be351ac3236))
* **arc:** install an optional runner reaper CronJob in each runner namespace ([a60458f](https://github.com/ExaDev/github-runner/commit/a60458f9ce07a219fff16523433166087cbf90a4))
* **arc:** set activeDeadlineSeconds on runner pods when configured ([7964cbd](https://github.com/ExaDev/github-runner/commit/7964cbd2f4fd16332ae8ec6f06d7753f5160c449))

### Code Refactoring

* **arc:** share the App installation token minting between jobs ([58e29be](https://github.com/ExaDev/github-runner/commit/58e29be445197310099fe270283685afc83fc079))
* **arc:** word a refused token mint for any permission ([77cecc7](https://github.com/ExaDev/github-runner/commit/77cecc76332a43883db2b23ab8f9dd1a129ae49b))

### Documentation

* **arc:** document the runner reaper, its bound, permission and safety ([2578475](https://github.com/ExaDev/github-runner/commit/2578475bcf43a85c9e6a365def9e86c372163229))

### Tests

* **arc:** check the reaper reads only the assigned runners' runs by run id ([c9d7f3b](https://github.com/ExaDev/github-runner/commit/c9d7f3b0f838002f202530a91f4f75be034a2a46))
* **arc:** show the runner reaper deleting stuck runners in kind ([8b37eab](https://github.com/ExaDev/github-runner/commit/8b37eab3d4ae194c06d0f3a7a6ad204595a51c37))

## [1.25.0](https://github.com/ExaDev/github-runner/compare/v1.24.0...v1.25.0) (2026-10-08)

### Features

* **arc:** add an optional pull-through registry cache for dind runners ([223786b](https://github.com/ExaDev/github-runner/commit/223786b0b73bd0dae3ddb6179a786c41bf2a8cc7))

### Bug Fixes

* **arc:** let the registry cache answer referrers lookups ([3d1dc84](https://github.com/ExaDev/github-runner/commit/3d1dc849fc78e7ea3c783d04ca1caff837a8a9a3))

### Documentation

* **arc:** document the registry cache, its pull paths and its security ([670dd87](https://github.com/ExaDev/github-runner/commit/670dd8721decebafa0d7c4aeaf3475bb486347ac))

### Tests

* **arc:** make the registry cache test independent of the host's Docker ([62c3cfc](https://github.com/ExaDev/github-runner/commit/62c3cfc7addc2dcdab5fcfb9c4083ef7649378a2))
* **arc:** prove pulls go through the registry cache and fail open in kind ([0bb0dcf](https://github.com/ExaDev/github-runner/commit/0bb0dcf2ae77b93337ce563a28c4192b518cc692))
* **capabilities:** ignore Helm 4's pull notice when reading the rendered chart ([159ae13](https://github.com/ExaDev/github-runner/commit/159ae13c954e3d7d2eedc86e3e89f364b4c55c9f))

### Continuous Integration

* run the registry cache integration test on pull requests ([7553f15](https://github.com/ExaDev/github-runner/commit/7553f15e34aeb41c7c27452c6cdcb9e99ca20b75))

## [1.24.0](https://github.com/ExaDev/github-runner/compare/v1.23.0...v1.24.0) (2026-10-08)

### Features

* **tool-images:** add a build runner image with a C toolchain ([6df87bf](https://github.com/ExaDev/github-runner/commit/6df87bff8cd24897c41b93c7e6ce2ed952f5cd65))
* **tool-images:** add GLPK and MariaDB Connector/C system-library images ([3d9e6b6](https://github.com/ExaDev/github-runner/commit/3d9e6b6c87250a3affa58b9136da4ac3aa7c1131))

## [1.23.0](https://github.com/ExaDev/github-runner/compare/v1.22.1...v1.23.0) (2026-10-08)

### Features

* **arc:** run public images without a pull Secret ([f5fe08f](https://github.com/ExaDev/github-runner/commit/f5fe08f2c43d579e5f866710a4a17aed5e0679a9))

## [1.22.1](https://github.com/ExaDev/github-runner/compare/v1.22.0...v1.22.1) (2026-10-08)

### Documentation

* **arc:** pin the capability example to the published tool images ([d00c919](https://github.com/ExaDev/github-runner/commit/d00c919a2f3c74179f6d674b173c264eb7428c96))
* drop the note that no release has run yet ([8245c61](https://github.com/ExaDev/github-runner/commit/8245c61a8feb9b2cfc59d973e96188463d0580e9))

## [1.22.0](https://github.com/ExaDev/github-runner/compare/v1.21.0...v1.22.0) (2026-10-07)

### Features

* **cluster:** register a node with taints set per host ([85171e6](https://github.com/ExaDev/github-runner/commit/85171e6ff1472f36df6235dc87b493450f90503e))

## [1.21.0](https://github.com/ExaDev/github-runner/compare/v1.20.0...v1.21.0) (2026-10-07)

### Features

* install a standalone Python on hosts that have none ([fb1b5d0](https://github.com/ExaDev/github-runner/commit/fb1b5d093c49296a5d5f8673133718011e141fa8))

## [1.20.0](https://github.com/ExaDev/github-runner/compare/v1.19.0...v1.20.0) (2026-10-07)

### Features

* **autoscaler:** move a slot to a saturated pooled profile when the pool is at its ceiling ([0e75801](https://github.com/ExaDev/github-runner/commit/0e75801c4f3ec7f926ea551a254278f00cf8dcaa))

### Bug Fixes

* **autoscaler:** count runners from ephemeral runners and patch the state ConfigMap from a file ([0da00e9](https://github.com/ExaDev/github-runner/commit/0da00e919a6a8e9f15330f87d2b85bdae5b9b9dd))

## [1.19.0](https://github.com/ExaDev/github-runner/compare/v1.18.0...v1.19.0) (2026-10-07)

### Features

* **arc:** add system-library capabilities ([fab2a78](https://github.com/ExaDev/github-runner/commit/fab2a78141a32d030b94d43b28e7470aaf8d1db3))
* **tool-images:** add reference system-library payload images ([4b2b973](https://github.com/ExaDev/github-runner/commit/4b2b9730a862290249dcc508edf7d4e9f3f48ba5))

### Documentation

* describe system-library capabilities and the payload contract ([7111ffa](https://github.com/ExaDev/github-runner/commit/7111ffafb24a24f7380cf1c26b744bb9ba898684))

### Tests

* **capabilities:** carry a system-library capability through kind ([d0ae25a](https://github.com/ExaDev/github-runner/commit/d0ae25ad763c7fbb40460931d7f3b88acec80227))
* **capabilities:** prove each system-library payload works relocated ([5abdb4e](https://github.com/ExaDev/github-runner/commit/5abdb4eed17dca4bf34e922e864cfb62f0f4b364))

### Continuous Integration

* add a workflow that publishes the reference tool images ([e190279](https://github.com/ExaDev/github-runner/commit/e19027938b3b88a33f651ab94ec21acdd2941c38))
* **publish-tool-images:** check the pinned version with an if rather than && and || ([05d233a](https://github.com/ExaDev/github-runner/commit/05d233a81b6416597997a9e183579bd669ed78e7))

## [1.18.0](https://github.com/ExaDev/github-runner/compare/v1.17.2...v1.18.0) (2026-10-07)

### Features

* **arc:** add capabilities to scale-set profiles ([e0e6ce9](https://github.com/ExaDev/github-runner/commit/e0e6ce9817d9ed39cb0174879ffddb080d2411ca)), closes [#55](https://github.com/ExaDev/github-runner/issues/55)
* **tool-images:** add reference tool-cache capability images ([f33107f](https://github.com/ExaDev/github-runner/commit/f33107fa7693b3040bff3d9b30db06785e46ab1f)), closes [#55](https://github.com/ExaDev/github-runner/issues/55)

### Documentation

* describe runner capabilities and the tool-image contract ([f8421a6](https://github.com/ExaDev/github-runner/commit/f8421a6b5adf0b45b64d0f8d0d0bb557f6ac28dc)), closes [#55](https://github.com/ExaDev/github-runner/issues/55)

### Tests

* **capabilities:** run a capability end to end in kind ([0232461](https://github.com/ExaDev/github-runner/commit/023246197357c766f86a3949b08081f49a3d2495)), closes [#55](https://github.com/ExaDev/github-runner/issues/55)

## [1.17.2](https://github.com/ExaDev/github-runner/compare/v1.17.1...v1.17.2) (2026-10-07)

### Documentation

* document the br_netfilter requirement after a Colima VM restart ([09471b0](https://github.com/ExaDev/github-runner/commit/09471b010d3d1ef50653ebf2c1227528827b2553))

## [1.17.1](https://github.com/ExaDev/github-runner/compare/v1.17.0...v1.17.1) (2026-10-04)

### Bug Fixes

* **release:** commit the cluster role's stamped version with the release ([1f335cd](https://github.com/ExaDev/github-runner/commit/1f335cd65ab9cb90a71e085a1264a67f8eba4614))

## [1.17.0](https://github.com/ExaDev/github-runner/compare/v1.16.0...v1.17.0) (2026-10-04)

### Features

* **cluster:** let a host without API access skip the node version stamp ([5d3829b](https://github.com/ExaDev/github-runner/commit/5d3829b6f5ebccf842aef3e20fb01dfc54064541))
* publish each scope's deployed collection version in fleet-health.json ([485ea54](https://github.com/ExaDev/github-runner/commit/485ea54901dfd2fdb0e4eccea800858cf8bbdcf1))

### Bug Fixes

* **arc:** restore the collection version and deployed-state defaults the release stamps ([beeba32](https://github.com/ExaDev/github-runner/commit/beeba32e965f77d1adfc6dea80d6142f6f2b664f))

### Documentation

* name the deployed-state ConfigMap in the heartbeat's RBAC summary ([7427102](https://github.com/ExaDev/github-runner/commit/742710280dfc2ea98982fd6e31ebca1fd817990f))

## [1.16.0](https://github.com/ExaDev/github-runner/compare/v1.15.0...v1.16.0) (2026-10-04)

### Features

* **heartbeat:** show how broad and how long the measured peaks are ([a9d8076](https://github.com/ExaDev/github-runner/commit/a9d8076ae8a253d44a58780a73797360ee0f6ad8))

## [1.15.0](https://github.com/ExaDev/github-runner/compare/v1.14.0...v1.15.0) (2026-10-03)

### Features

* **heartbeat:** publish the distribution of measured job peak memory ([9434c80](https://github.com/ExaDev/github-runner/commit/9434c8088a79842c0ae409fad21ae63501ac30be))

## [1.14.0](https://github.com/ExaDev/github-runner/compare/v1.13.0...v1.14.0) (2026-10-03)

### Features

* **arc:** let runner pods create events so jobs can record their peak memory ([8fcfe9d](https://github.com/ExaDev/github-runner/commit/8fcfe9d81987ac240685dfd3dde104f809b8754a))
* **autoscaler:** collect the peaks the runners measured ([b72bf02](https://github.com/ExaDev/github-runner/commit/b72bf0263117b5acacc4671eb7cf920d142aebb5))
* **runner:** record each job's peak memory from a job-completed hook ([850bbd8](https://github.com/ExaDev/github-runner/commit/850bbd8acb0ba2cfdc07776b90e872ad3c829256))

## [1.13.0](https://github.com/ExaDev/github-runner/compare/v1.12.0...v1.13.0) (2026-10-03)

### Features

* **autoscaler:** record each job's observed peak memory ([77ac920](https://github.com/ExaDev/github-runner/commit/77ac920e544d8b9872847afd87d1cfa7b180abe8))

## [1.12.0](https://github.com/ExaDev/github-runner/compare/v1.11.1...v1.12.0) (2026-10-03)

### Features

* **arc:** refuse a controller version change while runners are running ([eeb7259](https://github.com/ExaDev/github-runner/commit/eeb7259e45b218581fab70faf69f9cd8c2f19961))

## [1.11.1](https://github.com/ExaDev/github-runner/compare/v1.11.0...v1.11.1) (2026-10-03)

### Documentation

* **arc:** record how to upgrade ARC on a live fleet ([ca76881](https://github.com/ExaDev/github-runner/commit/ca76881b2cba3ec1cde5c05b8c22283f2c4fe104))

## [1.11.0](https://github.com/ExaDev/github-runner/compare/v1.10.4...v1.11.0) (2026-10-03)

### Features

* **arc:** apply the controller chart's CRDs before installing or upgrading it ([78ae73c](https://github.com/ExaDev/github-runner/commit/78ae73c57d9ca91276d4f8f16f6c5a17ca40ecce))

### Tests

* **arc:** keep helm's warnings out of the manifests sent to the API server ([3d9bdd7](https://github.com/ExaDev/github-runner/commit/3d9bdd7e177be834d6794efd9e988a24f7bc49b4))
* **arc:** name the controller service account when rendering the scale-set chart ([4f768c5](https://github.com/ExaDev/github-runner/commit/4f768c5739a5dca3196f31ec380814b2d36b2576))

## [1.10.4](https://github.com/ExaDev/github-runner/compare/v1.10.3...v1.10.4) (2026-10-03)

### Bug Fixes

* **autoscaler:** lower a pooled total that is above the ceiling ([473e733](https://github.com/ExaDev/github-runner/commit/473e733c5145296b04338dca6082fc155f83aa7f))

## [1.10.3](https://github.com/ExaDev/github-runner/compare/v1.10.2...v1.10.3) (2026-10-03)

### Bug Fixes

* **image:** install python3-venv so actions that build a virtualenv can run ([4cb7352](https://github.com/ExaDev/github-runner/commit/4cb73522ea7ea65b25c2b6cff71d8fa1c8747efd))

## [1.10.2](https://github.com/ExaDev/github-runner/compare/v1.10.1...v1.10.2) (2026-10-03)

### Bug Fixes

* **autoscaler:** read an absent currentRunners as zero running runners ([6149ed2](https://github.com/ExaDev/github-runner/commit/6149ed2f9dbddac9bb65a1fc1d55df137071115a))

## [1.10.1](https://github.com/ExaDev/github-runner/compare/v1.10.0...v1.10.1) (2026-10-03)

### Bug Fixes

* **heartbeat:** stop vouching for the fleet when a scale set or its listener is missing ([6bbe74f](https://github.com/ExaDev/github-runner/commit/6bbe74f79d74a03da607f9557147e59e8b2f0130))

### Tests

* **heartbeat:** assert what each tick writes to the gist ([64dda97](https://github.com/ExaDev/github-runner/commit/64dda9781376c58bbe11366f29f8a75e17a42562))

## [1.10.0](https://github.com/ExaDev/github-runner/compare/v1.9.0...v1.10.0) (2026-10-03)

### Features

* **cluster:** prune stale build cache and dangling images on every host ([e683de7](https://github.com/ExaDev/github-runner/commit/e683de7d83b2eeeb2942b8e922885912de6a05a4))

### Bug Fixes

* **cluster:** leave the docker-prune container unnamed so projects on one daemon do not collide ([1a7133e](https://github.com/ExaDev/github-runner/commit/1a7133ef3c69a59a208559acf643acdddec1643e))

## [1.9.0](https://github.com/ExaDev/github-runner/compare/v1.8.1...v1.9.0) (2026-10-03)

### Features

* **heartbeat:** publish why the fleet is unhealthy and which nodes are under pressure ([56cb613](https://github.com/ExaDev/github-runner/commit/56cb6138d5d36900355f659d61490675cb3d625f))
* **platform:** run the platform pods above runner pods with a local-storage request ([d6d4a69](https://github.com/ExaDev/github-runner/commit/d6d4a69a3f20e57e1ac03f3b8d2eea00abbb3af1))

### Bug Fixes

* **platform:** render the priority class as a template the node recovery test also applies ([bcbdab7](https://github.com/ExaDev/github-runner/commit/bcbdab7f780b33e1157cdd4be694238c41de36a8))

### Tests

* **platform:** cover the autoscaler and heartbeat decisions against a scripted kubectl ([f697649](https://github.com/ExaDev/github-runner/commit/f697649a401664f746d5e8ea756ba9815b3f4196))

## [1.8.1](https://github.com/ExaDev/github-runner/compare/v1.8.0...v1.8.1) (2026-10-03)

### Build System

* **hooks:** run commitlint on every commit message locally ([1682bab](https://github.com/ExaDev/github-runner/commit/1682babcb853e3303f16cfc1b181ad21a38e61fb))

## [1.8.0](https://github.com/ExaDev/github-runner/compare/v1.7.0...v1.8.0) (2026-10-03)

### Features

* **heartbeat:** stop vouching for the fleet while runner pods cannot be scheduled ([f875714](https://github.com/ExaDev/github-runner/commit/f875714c016bac0a01fced9b1983b2b818457903))

### Bug Fixes

* **autoscaler:** read every target before failing safe, lower on unschedulable runner pods ([9c3a824](https://github.com/ExaDev/github-runner/commit/9c3a8243a576f2763e163619a6026ab2f64a7ae9))

## [1.7.0](https://github.com/ExaDev/github-runner/compare/v1.6.0...v1.7.0) (2026-09-30)

### Features

* **arc:** let a profile run on burst nodes only ([44de91b](https://github.com/ExaDev/github-runner/commit/44de91b6d5cec772cc4efe21be45d25417370cd2))

## [1.6.0](https://github.com/ExaDev/github-runner/compare/v1.5.2...v1.6.0) (2026-09-30)

### Features

* **arc:** let a sized profile's runner pods overflow onto burst nodes ([94a0b2b](https://github.com/ExaDev/github-runner/commit/94a0b2bfc08c1604f6b9c324f3ef6480b794f7a9))

## [1.5.2](https://github.com/ExaDev/github-runner/compare/v1.5.1...v1.5.2) (2026-09-28)

### Bug Fixes

* register gcc-11/g++-11 as the generic gcc/g++/cc/c++ alternatives ([ebfd896](https://github.com/ExaDev/github-runner/commit/ebfd8964633356943fdbb18604f2b2875b8a570a))

## [1.5.1](https://github.com/ExaDev/github-runner/compare/v1.5.0...v1.5.1) (2026-09-28)

### Bug Fixes

* install make in the runner image for native addon builds ([e53aad6](https://github.com/ExaDev/github-runner/commit/e53aad62e588446332b050b55b1e8783033ded7f))

## [1.5.0](https://github.com/ExaDev/github-runner/compare/v1.4.0...v1.5.0) (2026-09-28)

### Features

* **arc:** pool multiple autoscaled profiles into one shared budget ([82eddac](https://github.com/ExaDev/github-runner/commit/82eddacd5891c01bf15cb88ae1e6fa10ae11e624))

### Bug Fixes

* **arc:** drop unnecessary $/${} on arithmetic array subscripts ([78be6df](https://github.com/ExaDev/github-runner/commit/78be6dfdcecf211cda61c0b64d99d3207b646423))

## [1.4.0](https://github.com/ExaDev/github-runner/compare/v1.3.1...v1.4.0) (2026-09-26)

### Features

* **cluster:** pin the Docker context the role drives per host ([63bb283](https://github.com/ExaDev/github-runner/commit/63bb283677690b213d1b17c1a0c046265ee2272c))

### Tests

* **cluster:** prove a pinned Docker context wins over the current one ([794a6a6](https://github.com/ExaDev/github-runner/commit/794a6a60508c75cbaaa27b0dcb4b6cbcdcd7c1af))
* **cluster:** return the playbook status from the mesh harness run_role ([eab77e0](https://github.com/ExaDev/github-runner/commit/eab77e06d32a6462765759a69224b6bd8c2d1d63))

## [1.3.1](https://github.com/ExaDev/github-runner/compare/v1.3.0...v1.3.1) (2026-09-26)

### Bug Fixes

* **cluster:** refuse Docker Compose 2.37.1 to 2.38.x ([b99ae54](https://github.com/ExaDev/github-runner/commit/b99ae54e1576eab76b6d67cd202f126c83d81149))

### Tests

* **mesh:** cover both sides of the faulty Compose range ([224dfac](https://github.com/ExaDev/github-runner/commit/224dfacdbec4c39c87bbf3c7c8b2f1248ee5dedf))

## [1.3.0](https://github.com/ExaDev/github-runner/compare/v1.2.2...v1.3.0) (2026-09-26)

### Features

* **arc:** taint a stopped node out of service so its pods are replaced ([8d6d44b](https://github.com/ExaDev/github-runner/commit/8d6d44b8bb4b78f388f02aed05a8c52772f52abb)), closes [#2](https://github.com/ExaDev/github-runner/issues/2)

### Tests

* **arc:** prove node recovery by stopping a worker in a kind cluster ([6476a2f](https://github.com/ExaDev/github-runner/commit/6476a2fe1e5565ab252e9e9b843551a290ead7b6))

## [1.2.2](https://github.com/ExaDev/github-runner/compare/v1.2.1...v1.2.2) (2026-09-26)

### Bug Fixes

* **arc:** read the App's id from an existing App Secret ([e0854d2](https://github.com/ExaDev/github-runner/commit/e0854d24506d26650e3197d6d7f425ca1814f36e))

## [1.2.1](https://github.com/ExaDev/github-runner/compare/v1.2.0...v1.2.1) (2026-09-26)

### Bug Fixes

* **arc:** count this host's orgs however they were supplied ([c731751](https://github.com/ExaDev/github-runner/commit/c7317512d4c47098b1342fd507df9d072470d156))

## [1.2.0](https://github.com/ExaDev/github-runner/compare/v1.1.0...v1.2.0) (2026-09-26)

### Features

* **arc:** let the App setup write the App Secret and remove the key ([7f64f21](https://github.com/ExaDev/github-runner/commit/7f64f21bea9d9f2a3689b1be26d7a27122fa6054))
* **arc:** measure the runner ceiling from each node's free capacity ([a9a498b](https://github.com/ExaDev/github-runner/commit/a9a498b7c03b5cd1741b0b71cf53cd93cf96f1dc))
* **arc:** mint the image pull secret from the runners' GitHub App ([6d1c8a3](https://github.com/ExaDev/github-runner/commit/6d1c8a3c17555cf5b9d57608d896c59af74335f6))

### Bug Fixes

* **arc:** keep each org's resolved installation id to that org ([6c1b65a](https://github.com/ExaDev/github-runner/commit/6c1b65a1b0026241d57b1a186c0bee5b80f1973b))

### Tests

* **arc:** run the pull secret renewal CronJob in a kind cluster ([45807a9](https://github.com/ExaDev/github-runner/commit/45807a92304bd71e5b1af70834ce864a7ffde172))

## [1.1.0](https://github.com/ExaDev/github-runner/compare/v1.0.3...v1.1.0) (2026-09-25)

### Features

* **arc:** describe the role's variables in an argument spec ([e565cdb](https://github.com/ExaDev/github-runner/commit/e565cdbdf3c33c601ee01f86f1e22c6ab80f707d))
* **arc:** let orgs and scale-set profiles override their names and labels ([5d2a9b6](https://github.com/ExaDev/github-runner/commit/5d2a9b6f80a43a761ec8052c92a72829f07b1891))
* **arc:** make the controller's release name and namespace configurable ([619ac9e](https://github.com/ExaDev/github-runner/commit/619ac9e4cac89a0347d2ef2ac74976c9f1b29323))
* **arc:** use an existing image pull Secret without managing it ([4d2efe6](https://github.com/ExaDev/github-runner/commit/4d2efe61bccb2b4cbd46214e61a18e7aad972564))

## [1.0.3](https://github.com/ExaDev/github-runner/compare/v1.0.2...v1.0.3) (2026-09-25)

### Bug Fixes

* **cluster:** never delete a server's Node object when clearing a stale registration ([826b66e](https://github.com/ExaDev/github-runner/commit/826b66e4ba1302bc36f5b64be4b0b81f9c72d260))

## [1.0.2](https://github.com/ExaDev/github-runner/compare/v1.0.1...v1.0.2) (2026-09-25)

### Bug Fixes

* **cluster:** clear only the registrations of nodes that have not rejoined ([e789205](https://github.com/ExaDev/github-runner/commit/e7892053e46dac025df0afa5dca00e14d9f05c68))

## [1.0.1](https://github.com/ExaDev/github-runner/compare/v1.0.0...v1.0.1) (2026-09-25)

### Bug Fixes

* **release:** attach the collection tarball to the GitHub release ([32cafd5](https://github.com/ExaDev/github-runner/commit/32cafd5055ef4220ff6f7e6c4d933591cf5a920d))

## 1.0.0 (2026-09-25)

### ⚠ BREAKING CHANGES

* is major, feat is minor, every other conventional type
(fix, perf, refactor, docs, and so on) is patch, matching
commitlint.config.js's own accepted types one for one.

Its exec step runs scripts/release/stamp_version.py, which writes the
new version into galaxy.yml's version field and into the arc role's
two published-image tag defaults (github_runner_arc_heartbeat_image,
github_runner_arc_autoscaler_image), matched by variable name rather
than line number so it stays correct against concurrent edits to that
file, then builds the collection tarball. The git step commits the
changelog and both stamped files back to main with a skip-ci release
commit; the github step attaches the tarball to the GitHub Release;
the exec publish step pushes to Ansible Galaxy only when a
GALAXY_API_KEY is actually configured.
* .env.bootstrap's EXADEV_APP_ID, EXADEV_APP_INSTALLATION_ID and EXADEV_APP_PRIVATE_KEY_PATH are now RUNNER_APP_ID, RUNNER_APP_INSTALLATION_ID and RUNNER_APP_PRIVATE_KEY_PATH, alongside the new RUNNER_ORG, RUNNER_IMAGE and RUNNER_VALUES_FILE or RUNNER_MAX_RUNNERS, and the autoscaler's budget, ceiling and floor no longer default to ExaDev's pool.
* **cluster:** github_runner_cluster_repo_root is replaced by github_runner_cluster_dir, with no alias. A host that ran Compose in a checkout keeps its cluster by setting github_runner_cluster_dir to that checkout, and, if the checkout's directory is not called github-runner, github_runner_cluster_compose_project to that directory's name.
* the github_runner_secrets role is renamed to
github_runner_secrets_onepassword and runs only with
github_runner_secrets_source: onepassword. Its variables are renamed
(github_runner_secrets_vault, _item and _cache_path become
github_runner_secrets_onepassword_vault, _item and _cache_path), and
github_runner_secrets_provided is gone: set the cluster and ARC roles'
variables directly.
* **cluster:** github_runner_cluster_create_tailscale_join_key and
github_runner_cluster_create_headscale_join_key are replaced by
github_runner_cluster_join_key_path and
github_runner_cluster_join_key_listener.
* **arc:** github_runner_arc_org_private_keys is gone. Put each
org's PEM key in its private_key field instead, and drop
org_private_keys from github_runner_secrets_provided.
* github_runner_arc_values_dir is a control-node path with
no default; the autoscaler is installed only for a profile that sets
autoscale: true; github_runner_arc_autoscaler_usable_budget_gi,
_max_ceiling and _floor have no defaults; and the autoscaler image needs
AUTOSCALER_NAMESPACE, AUTOSCALER_RELEASE_NAME and the pool figures set.
* choose k3s servers and agents from the inventory
* split cluster, ARC, secrets and k8s client roles
* move roles and playbook to an Ansible collection layout

### Features

* accept secrets supplied directly as an alternative to 1Password ([8ae7572](https://github.com/ExaDev/github-runner/commit/8ae75726e6210a9a3ea93ccc15c37dc84667b990))
* add a hosted-Headscale mesh provider ([ee82844](https://github.com/ExaDev/github-runner/commit/ee82844acdaf8c5d0e7f3ab231385ff7664f3b0d))
* add a manual workflow to generate load for the autoscaler ([c490889](https://github.com/ExaDev/github-runner/commit/c490889deb38491dc0a7145d1a7f89e7e3d23c14))
* add a playbook that promotes the Headscale warm standby ([15f8878](https://github.com/ExaDev/github-runner/commit/15f8878d18bfb2245ec988390bd30a18acf18543))
* add an ARC-only playbook for an existing cluster ([5c74e03](https://github.com/ExaDev/github-runner/commit/5c74e03025298f8af6caf26eba0448a2a2f44c91))
* add an existing-Headscale mesh provider ([444099c](https://github.com/ExaDev/github-runner/commit/444099ccbe7587c605bbab2634588c38aeadf767))
* add an in-cluster Headscale mesh provider ([2eeaed0](https://github.com/ExaDev/github-runner/commit/2eeaed064583ad822ee5b409fa6409f739079144))
* add ARC metrics and listener readiness and liveness probes ([695e5f1](https://github.com/ExaDev/github-runner/commit/695e5f1364147bc92993972282141867da2c06c5))
* add CI with a Required Checks junction job ([41db343](https://github.com/ExaDev/github-runner/commit/41db3434b199d5a0facc0225efa0635fae869e25)), closes [ExaDev/github-runner#2](https://github.com/ExaDev/github-runner/issues/2)
* add Docker CLI and buildx plugin to the runner image ([0ebce9e](https://github.com/ExaDev/github-runner/commit/0ebce9eec1ebb97e685ead17badbfae129314719))
* add filters that expand ARC org profiles, derive a runner ceiling and split image references ([d2bd850](https://github.com/ExaDev/github-runner/commit/d2bd850b870193467de630c60c48e2e48cfa7261))
* add heartbeat health check for runner-fallback-action ([d7d1091](https://github.com/ExaDev/github-runner/commit/d7d10912f9501fc7fa12ea72507c42548e173761))
* add k3s agent service and TLS SAN flag to compose ([1280a62](https://github.com/ExaDev/github-runner/commit/1280a62a4ed2868a57ddcd95df02c1d7f3bd1811))
* add self-contained Ansible inventory and playbook ([d8953db](https://github.com/ExaDev/github-runner/commit/d8953db16e48aa2e19b6d11b8e9b6bd27e3f907f))
* add the autoscaler container image and poll loop ([ecfac73](https://github.com/ExaDev/github-runner/commit/ecfac732c77d16233124b80a8b76bcc162046f8e))
* add the usage-driven maxRunners autoscaler script ([8eb8fd8](https://github.com/ExaDev/github-runner/commit/8eb8fd8788198b9b9a7af69334b00bd6b5330013))
* allow a single-server cluster on SQLite ([88307c9](https://github.com/ExaDev/github-runner/commit/88307c91bd4ec58a13bb453eb06f02d9cd27eeff))
* **ansible:** add primary/agent node role split to github_runner_arc ([934b9d5](https://github.com/ExaDev/github-runner/commit/934b9d514a139453a23c0d84d22117e294b5db83))
* **ansible:** cache the 1Password secrets read on the control node ([c517d9f](https://github.com/ExaDev/github-runner/commit/c517d9f36ec9a151f24e934eeb22fd5c07b8446a))
* **ansible:** give each node its own node-affinitized scale-set profile ([9ea16d0](https://github.com/ExaDev/github-runner/commit/9ea16d08ab4836f0ddc34fb8bdfe43faeed279ed))
* **ansible:** install helm and kubectl via homebrew on primary hosts ([986fedf](https://github.com/ExaDev/github-runner/commit/986fedf7bf9ee26c0dfab3716856a3654048f80e))
* **ansible:** let a scale-set profile opt out of its org's shared label ([b9dcb0f](https://github.com/ExaDev/github-runner/commit/b9dcb0fb5361cf8d7094ae62fbb05083385ffa6b))
* **ansible:** provision the Tailscale ACL/join key and self-heal two stale-state failure modes ([057ebb1](https://github.com/ExaDev/github-runner/commit/057ebb177e7ee4f7b3a2a14c57f470e08b0c7711))
* **ansible:** self-heal a scale-set listener left pointing at a deleted EphemeralRunnerSet ([48275e1](https://github.com/ExaDev/github-runner/commit/48275e121c64f053ed697798aff3af4da3921357))
* **ansible:** thread K3S_NODE_IP through to every host ([9ad5241](https://github.com/ExaDev/github-runner/commit/9ad5241a6832056d2329082662d5e2492047bd69))
* **ansible:** thread the Tailscale join key through instead of node IPs ([54b035f](https://github.com/ExaDev/github-runner/commit/54b035fe9c6adbb29f70dbcf4e2f186c01385c28))
* **arc:** read each org's App key from its private_key ([ac1b879](https://github.com/ExaDev/github-runner/commit/ac1b879069fdb2f8ee60862879350476d13adcec))
* build and push all three images from the release workflow ([de104de](https://github.com/ExaDev/github-runner/commit/de104de92b20e28fff4e086ec0c75b8ba12ec9b1)), closes [#10](https://github.com/ExaDev/github-runner/issues/10)
* check ARC secrets exist before changing anything, and support pre-created ones ([63d42e7](https://github.com/ExaDev/github-runner/commit/63d42e737a7bbe15915ca5aae6cacc929255a8db))
* choose k3s servers and agents from the inventory ([e2386c2](https://github.com/ExaDev/github-runner/commit/e2386c2e828d62f36cdaee837a3f9a498eb2cc56))
* **ci:** add commitlint, ansible-lint, and a collection build check ([dda2978](https://github.com/ExaDev/github-runner/commit/dda29786c4c5e3d5e008c80723c03a942f2e10c8))
* **cluster:** back up Headscale with Litestream and keep a warm standby ([e538f98](https://github.com/ExaDev/github-runner/commit/e538f987bdf7f155cfff3d041692ba184ce68b5f))
* **cluster:** keep new join keys without calling the secrets role ([3befb78](https://github.com/ExaDev/github-runner/commit/3befb78643164d79c09467c115c127a498035c04))
* configure semantic-release for the collection version ([d190ed6](https://github.com/ExaDev/github-runner/commit/d190ed67b2ed7af1c8b78011005d7dee33bf4d19))
* create the runners' GitHub App through the manifest flow ([9b8412f](https://github.com/ExaDev/github-runner/commit/9b8412f3cea1d66844619706896b4ddbea4aca1d))
* define github_runner_arc role defaults ([3736baf](https://github.com/ExaDev/github-runner/commit/3736bafee071326c9fd523ea8022d143415e6645))
* generalize the primary role into server/agent plus a fleet-health installer ([7aec978](https://github.com/ExaDev/github-runner/commit/7aec97802c140fb1db42c52573882dd55c13adc7))
* genuine 3-node k3s embedded-etcd HA control plane ([72e4b76](https://github.com/ExaDev/github-runner/commit/72e4b7622f4cae9be6d54752b99507260f1a014f))
* heartbeat as a docker-compose service refreshing a secret gist ([9f78ea7](https://github.com/ExaDev/github-runner/commit/9f78ea7244a1571b44808cc7c04920888f415139))
* initial ExaDev self-hosted runner setup ([8665b12](https://github.com/ExaDev/github-runner/commit/8665b12c283478c61d56fec2631d4ad3b80abb4f))
* install one org's namespace, secrets, and runner scale set ([42fdcf8](https://github.com/ExaDev/github-runner/commit/42fdcf897af6ab5cc039616340f81bcd86962fcc))
* let nodes register with a control server other than Tailscale's ([140163a](https://github.com/ExaDev/github-runner/commit/140163a55801377a5a5cdfcde10fcc584d67bcab))
* make 1Password an optional secrets adapter ([f249f55](https://github.com/ExaDev/github-runner/commit/f249f55422bdd1b68bbff0bebeb8cfc3dbedfb27))
* merge the k3s and k3s-server compose services into one ([f13657a](https://github.com/ExaDev/github-runner/commit/f13657a691aaa3b164384bc4993a75eedcf7fbea))
* orchestrate the github_runner_arc role's bootstrap sequence ([1992d42](https://github.com/ExaDev/github-runner/commit/1992d42af2bfa4fb0a0f27678a75869133da6aa2))
* prove the image pull credential can read each image before writing it ([8ee3b79](https://github.com/ExaDev/github-runner/commit/8ee3b7954cabe000288ee205205ecbfe51e055e0))
* rebuild on Kubernetes (ARC) instead of Docker Compose fleet ([ab10c64](https://github.com/ExaDev/github-runner/commit/ab10c6424c6e705d67d5821ed0b682339db9f10f))
* republish the autoscaler status in the heartbeat gist ([50feb75](https://github.com/ExaDev/github-runner/commit/50feb7536bc3a094d887955baab27ac0bff9ad1e))
* resolve a GitHub App installation ID via a signed JWT ([1244c29](https://github.com/ExaDev/github-runner/commit/1244c2975ce76b35161e7815615ac5524092fe41))
* restrict ARC pods to labelled nodes ([8289cdc](https://github.com/ExaDev/github-runner/commit/8289cdc42c4737e78d8788104cf31950a442f0ac))
* run autoscaler as an in-cluster Deployment, read pressure cluster-wide ([fac57e9](https://github.com/ExaDev/github-runner/commit/fac57e9af204772ccfdf70fe28f12d3e3d5b9cf4))
* run heartbeat as an in-cluster Kubernetes Deployment ([76e82dd](https://github.com/ExaDev/github-runner/commit/76e82dd83f349fe9570e6029e426b65431a3722f))
* run more than one ARC controller replica, spread across nodes ([c042bfa](https://github.com/ExaDev/github-runner/commit/c042bfa7cf64ecb9ff4bdc9271fff863081b31e0))
* run Tailscale inside k3s itself via k3s's native --vpn-auth ([3e63834](https://github.com/ExaDev/github-runner/commit/3e638344e4bb1d64685bc3a895491fd67587623c))
* run the autoscaler as a docker-compose service ([3708d9a](https://github.com/ExaDev/github-runner/commit/3708d9a5923dd4edef85da9904094b62e48c2951))
* template docker-compose's .env from role vars ([bf29037](https://github.com/ExaDev/github-runner/commit/bf290377622356938916354e0314c8b537ea118c))
* trigger an immediate autoscaler reconcile after installing an org ([3728259](https://github.com/ExaDev/github-runner/commit/372825917c773e2caf06a7606b09b6dd9ecc4fab))
* trigger an immediate autoscaler reconcile after installing an org ([e53b764](https://github.com/ExaDev/github-runner/commit/e53b764f0e47aceb3354f1098826fe1740a53e98)), closes [ExaDev/github-runner#3](https://github.com/ExaDev/github-runner/issues/3)
* unpin ordinary CI runner pods from a specific machine, replacing nodeSelector with Guaranteed QoS ([8d0dd71](https://github.com/ExaDev/github-runner/commit/8d0dd71d12aac50e1a3cb9d5474e70c8a96c37de))

### Bug Fixes

* advertise each host's real IP as its k3s node identity ([a2514a1](https://github.com/ExaDev/github-runner/commit/a2514a10aa3332de7943b10b7ca8331faaa9eebc))
* advertise etcd peer traffic on each server's real Tailscale IP ([ff99e1c](https://github.com/ExaDev/github-runner/commit/ff99e1c09483ce6f3f350c92bb0da52b59bfe88a))
* bootstrap the heartbeat gist only when no host in the fleet has one ([b8d9024](https://github.com/ExaDev/github-runner/commit/b8d90242f4d6b3039e1d280e8a9aa2fd588fef98))
* build the runner image on the fleet's own builder profile ([deb3480](https://github.com/ExaDev/github-runner/commit/deb34809d8a785dcfaed3beacf90a250fb1ba1df))
* **cluster:** let the Headscale standby tasks honour DOCKER_HOST ([ddcbf3e](https://github.com/ExaDev/github-runner/commit/ddcbf3e5495c6dbf1c25592bd8bb5e011ddf1bfd))
* create the autoscaler-status ConfigMap only when it is absent ([a5122d5](https://github.com/ExaDev/github-runner/commit/a5122d57802c0fd4cc9aa6ab775d8135d85fe24c))
* declare exadev-runners as a known self-hosted label for actionlint ([3ebb190](https://github.com/ExaDev/github-runner/commit/3ebb19002ace2f3fd46a5f0e54b7e05221483173))
* delete stale kubeconfig on k3s start; rename .env.arc to .env ([c85a6cb](https://github.com/ExaDev/github-runner/commit/c85a6cbd9c010f8c64d39635406f9c640d96cb03))
* derive the play's PATH without depending on ungathered facts ([8b05856](https://github.com/ExaDev/github-runner/commit/8b058566d15ea24b26663ccf7a614925ca37709a))
* detect hadolint's architecture and drop the sudo dependency ([446ea2a](https://github.com/ExaDev/github-runner/commit/446ea2a03b56025b4d62d085d6335682ec20a131))
* drop the global etcd-arg listen-peer-urls override ([e8a6f52](https://github.com/ExaDev/github-runner/commit/e8a6f52561be264052f071852eadf78be8dc453f))
* escape the TLS SAN loop variable and soft-default cross-profile-only env vars ([fc0e325](https://github.com/ExaDev/github-runner/commit/fc0e32537067a0278c5a19ac7944cf17eaeb2d1f))
* export variables from .env.arc so child processes see them ([8c2b7a7](https://github.com/ExaDev/github-runner/commit/8c2b7a71d9d0fada49a1bab8d402023cbec090e3))
* fail fast on a missing repo root, provision a venv, detect the real Docker context, and read every secret in one shell call ([f17973d](https://github.com/ExaDev/github-runner/commit/f17973de4622ecdc8978ead4d0f4dba966bcdcf4))
* fetch the tailnet ACL even in check mode ([3a9d69c](https://github.com/ExaDev/github-runner/commit/3a9d69c7f42e449466a566ff0d20a73ee6308cc1))
* give the heartbeat launchd job a PATH that includes Homebrew ([dc4d1dc](https://github.com/ExaDev/github-runner/commit/dc4d1dc6e7c9856181f0284639c889b09a8392df))
* grant autoscaler core nodes read alongside nodes.metrics.k8s.io ([c672a14](https://github.com/ExaDev/github-runner/commit/c672a142fdf82c91fcc1280c005de2d5740c5732))
* grant autoscaler core pods read alongside pods.metrics.k8s.io ([a54506e](https://github.com/ExaDev/github-runner/commit/a54506ebbe1c83ada7dfda06ae37ba7f38577400))
* heartbeat via host networking; stable k3s node name ([8668334](https://github.com/ExaDev/github-runner/commit/8668334394b14989149e0810692d56e4dea77fed))
* keep mesh-addressed traffic from leaving a node that is off the mesh ([f3d0388](https://github.com/ExaDev/github-runner/commit/f3d0388caa1a73716fd544b3642770f034879aad)), closes [#44](https://github.com/ExaDev/github-runner/issues/44)
* keep the Headscale image local for in-cluster mesh recovery ([a275ebf](https://github.com/ExaDev/github-runner/commit/a275ebfa3cd629ffaf4a3e157baf554b69e4f495))
* keep the Headscale standby's follower out of promotion ([e520ebf](https://github.com/ExaDev/github-runner/commit/e520ebffd8b56055d455b1b83ecc1db362c44a2c))
* keep the temporary Headscale server until recovery has checked it ([d384e5a](https://github.com/ExaDev/github-runner/commit/d384e5a4d701ec432525f0cf5f3b4874ae4f374b))
* key node names and node-password cleanup on the effective node name ([8b10e8e](https://github.com/ExaDev/github-runner/commit/8b10e8e8d32b561175d2ea35b05598b5f5e41fa4))
* let the cluster role's Compose tasks honour DOCKER_HOST ([e7b6eee](https://github.com/ExaDev/github-runner/commit/e7b6eee36ab57e408d42afdcc0034a1fbc612ec2))
* match --disable=traefik --disable-network-policy on joining servers ([60e95d0](https://github.com/ExaDev/github-runner/commit/60e95d0632c05c7c27e2f420835cda36da8203a3))
* name the cluster role in the generated k3s .env header ([4e5f8f7](https://github.com/ExaDev/github-runner/commit/4e5f8f764bb1581b996cade876088458c4ac6fda)), closes [#32](https://github.com/ExaDev/github-runner/issues/32)
* only install Homebrew prerequisites on macOS hosts ([ed29ad2](https://github.com/ExaDev/github-runner/commit/ed29ad274d007b9b09e135caf332ce2fcacc7c69))
* prefer prebuilt wheels when installing Ansible and the kubernetes client ([6a714dc](https://github.com/ExaDev/github-runner/commit/6a714dc11bf23837631d8e2da6144a55c1b5712a))
* read each org's private key once, from the combined secrets read ([42e17b3](https://github.com/ExaDev/github-runner/commit/42e17b316e2ae0413664257ae43f586756a31806))
* remove duplicate homebrew task, guard the node-registration poll ([d36f4a7](https://github.com/ExaDev/github-runner/commit/d36f4a76e5358001b121222e89a66bb87fbff7c9))
* report why an in-cluster mesh recovery did not bring the bootstrap server back ([c1d3ade](https://github.com/ExaDev/github-runner/commit/c1d3ade6c3bbe4eeaa496e3420e8f428589ce2ff))
* require an explicit per-host repo root instead of the control node's ([f4050d7](https://github.com/ExaDev/github-runner/commit/f4050d7b4e89b9ecfa14cb74e398d9dba2f4087b))
* route required-checks through the same runner fallback ([fe3634c](https://github.com/ExaDev/github-runner/commit/fe3634ce147749de594edb9b6159be6e251ef3a2))
* run bootstrap.sh's local play under its own venv's Python ([9b58a81](https://github.com/ExaDev/github-runner/commit/9b58a819f0326dbb72ca6b938350dcb38fb52ca4))
* run the role's read-only lookups under --check ([6ed77c8](https://github.com/ExaDev/github-runner/commit/6ed77c88267be90dc3f982d550b257a097f9142d))
* scope the autoscaler compose service to the primary profile ([5fed3b4](https://github.com/ExaDev/github-runner/commit/5fed3b4672adf44fad0bb2c8252edf6e06fb4344))
* set --node-ip explicitly so config.PrivateIP picks up etcd's real peer address ([019b0e5](https://github.com/ExaDev/github-runner/commit/019b0e51afc2c02ab575a403cf6e4308bde80732))
* skip tailscale up when already authenticated, wait for real DNS before joining ([026b4a1](https://github.com/ExaDev/github-runner/commit/026b4a119124ba20a612c3fed285eb3f185dc979))
* source .env.arc before docker compose up, not after ([eb09869](https://github.com/ExaDev/github-runner/commit/eb0986954d6a176a6bb4f4c38173447cd05e8951))
* stop kubelet merging Tailscale's DNS search domains into pod resolv.conf ([43db6ef](https://github.com/ExaDev/github-runner/commit/43db6efe4b38f60575d9ef7b62a85e339de2ad10))
* tell flannel to use the node's external IP too ([f40dbaf](https://github.com/ExaDev/github-runner/commit/f40dbaf4d8fdfab833f279c1ada296a832f617b7))
* template .env from the combined secrets read, not per-field registers ([f163427](https://github.com/ExaDev/github-runner/commit/f163427a85b0e19b6d35f9bc848a60a8777fa839))
* use --node-external-ip, not --node-ip, for cross-node identity ([e291eec](https://github.com/ExaDev/github-runner/commit/e291eec25e7738eef5f82baff634d094556e7216))
* use an explicit if-block for the meminfo-read guard in autoscaler.sh ([26b0afe](https://github.com/ExaDev/github-runner/commit/26b0afe170cc0fec96ed7cb8925b9f43745195f3))
* wait for a node to actually exist, not just API reachability ([1e1bdc9](https://github.com/ExaDev/github-runner/commit/1e1bdc98525fa5afc915a920caaa2f5b518b44e3))
* wait for the bootstrap server to be a mesh peer before joining ([9c832fd](https://github.com/ExaDev/github-runner/commit/9c832fd8797a2ee3d0dc08a6628d2b2248bdddb2))
* word the generated .env header for both deployment paths ([b13ee04](https://github.com/ExaDev/github-runner/commit/b13ee043a1dcf266eb71c9af7b23610edc2887af))
* wrap the bun install pipe in bash -c for pipefail ([094ad1f](https://github.com/ExaDev/github-runner/commit/094ad1ffda5bfbd443ad558f88a5fa0d5ffa4f02))

### Code Refactoring

* **cluster:** ship the node runtime in the collection and run it from github_runner_cluster_dir ([a30fc6c](https://github.com/ExaDev/github-runner/commit/a30fc6cd310753dcb612f828aa0d67f51f419fd4))
* move ExaDev's fleet inventory and Helm values to github-runner-fleet ([e08b3af](https://github.com/ExaDev/github-runner/commit/e08b3afaf73dd3c175cf368b3ebf85070dfcbfac))
* move roles and playbook to an Ansible collection layout ([e2963cc](https://github.com/ExaDev/github-runner/commit/e2963cc5a8699c760de8241b1a63e6835a799bcc))
* render ARC values on the control node and validate before the cluster role ([28d8144](https://github.com/ExaDev/github-runner/commit/28d8144960ae2ad655fb61e95f52b1b38718377b))
* route the tailscale mesh through a provider interface ([8ec62ed](https://github.com/ExaDev/github-runner/commit/8ec62ed428f03f8a7f2b82262c86eb279e69a570))
* run bootstrap.sh through the Ansible role instead of duplicating it ([802d41c](https://github.com/ExaDev/github-runner/commit/802d41cab852a7217676b444d04b0e932dfd9c0f))
* sign the GitHub App JWT with a tested script instead of inline shell ([e356764](https://github.com/ExaDev/github-runner/commit/e3567643326a69a77413e2535f955d73d8c866f6))
* split cluster, ARC, secrets and k8s client roles ([88ed5cc](https://github.com/ExaDev/github-runner/commit/88ed5cc702b4990d84b1f22bcbd4d8f68e794f60))

### Documentation

* add a changelog file for the collection ([3d1b428](https://github.com/ExaDev/github-runner/commit/3d1b428a5d3bba4d4ce73c516ca1e98eb6ebdda0))
* add ansible-vault, env and 1Password example inventories ([184e969](https://github.com/ExaDev/github-runner/commit/184e969cdcc5c6e43ff35844c89c3db48dd61727))
* anchor determine-runner on exadev-runners as a deliberate choice ([1a8ab81](https://github.com/ExaDev/github-runner/commit/1a8ab81e1491b1b28f0654ca51694d533360ed59))
* correct the runner image build instructions ([562e93c](https://github.com/ExaDev/github-runner/commit/562e93cab9c5c7bb9666416cec7cb791f3ab3782)), closes [#10](https://github.com/ExaDev/github-runner/issues/10)
* describe bootstrap.sh as a local wrapper around the Ansible role ([5b06538](https://github.com/ExaDev/github-runner/commit/5b065389051a980250299b2899fd1421ae732514))
* describe the ARC role's profiles, validation, sizing and App setup ([ffc708a](https://github.com/ExaDev/github-runner/commit/ffc708ab44775836d2da785833a478a4e6424a0d))
* describe the collection without ExaDev's own hosts ([e929d19](https://github.com/ExaDev/github-runner/commit/e929d1989efd8255cb4096db554bfcbfcc4d5143))
* describe the two-role model and in-cluster fleet-health platform ([e1bd85b](https://github.com/ExaDev/github-runner/commit/e1bd85b2fd95dff78d7faa17db1df224d828c72e))
* document Headscale backups, the warm standby and their RTO and RPO ([e713ead](https://github.com/ExaDev/github-runner/commit/e713ead01e5fb2e1285b2a9339b434dfa849159e))
* document node roles, scale-set profiles, and Ansible's verified status ([bc1216b](https://github.com/ExaDev/github-runner/commit/bc1216b0e4a8545ead251ed80ff5c7b0d45644f3))
* document the Ansible deployment path ([25a9e1d](https://github.com/ExaDev/github-runner/commit/25a9e1df2181b92fbc1a7c94b7bb426b672b043a))
* document the mesh providers and add example inventories ([ca4d2f0](https://github.com/ExaDev/github-runner/commit/ca4d2f03b0a83e04422c6e3c07fc3f660a1d60bc))
* document the release process and drop the stale ubuntu-latest claim ([4078490](https://github.com/ExaDev/github-runner/commit/4078490daab01619d5bd462a5f72ffeb3690f96b)), closes [#10](https://github.com/ExaDev/github-runner/issues/10)
* document the stale AutoscalingListener EphemeralRunnerSet-not-found trap ([85ed7ac](https://github.com/ExaDev/github-runner/commit/85ed7ac0acd9c4e4e004d4ac8a0fcf34d05715e0))
* document the Tailscale vpn-auth setup and its DNS search-domain pitfall ([94d2449](https://github.com/ExaDev/github-runner/commit/94d2449f1c22d319dd59131396238a13646849f2))
* document the three node roles and the etcd-over-Tailscale HA gotchas ([e02e222](https://github.com/ExaDev/github-runner/commit/e02e2222f96b378605efdcd3fec0083f959b7aa3))
* document the usage-driven autoscaler ([b6dbf61](https://github.com/ExaDev/github-runner/commit/b6dbf61d6322cd0cfcbd2e1aad0ed4cad769426c))
* drop references to issues from before the repository was published ([8e830a1](https://github.com/ExaDev/github-runner/commit/8e830a107d2f423463441ac26292e2b2784a6b38))
* point stale build-runner-image.yml references at release.yml ([46432fe](https://github.com/ExaDev/github-runner/commit/46432fe79d8987957145bffa196836e838a9a84d))
* restructure README into standard getting-started/architecture/conventions sections ([4019942](https://github.com/ExaDev/github-runner/commit/4019942fe273331221b0d8837ea2d7f8756df1d8))
* say the k3s runtime files are mounted from the role's project directory ([13b2368](https://github.com/ExaDev/github-runner/commit/13b2368e1e90837523ea012a6d272d77882f3229))
* symlink AGENTS.md and CLAUDE.md to README.md ([d5fe140](https://github.com/ExaDev/github-runner/commit/d5fe1403280d6ceabdbb56a6adbe1b2e78d7da5f))

### Styles

* add the second space before the requirements comment ([42203b8](https://github.com/ExaDev/github-runner/commit/42203b8df61f55a5a7b39edbafc4ad6cb15ab060))
* put two spaces before the release workflow's permission comments ([abf1182](https://github.com/ExaDev/github-runner/commit/abf1182415eccc91ee5f04c9025e5b51c9e954a8))

### Tests

* add a Headscale mesh integration test ([9551c78](https://github.com/ExaDev/github-runner/commit/9551c7873913e19b239fcb6e7443260bae7d4ca8))
* add a permanent smoke-test workflow for the ARC scale set ([88f9f05](https://github.com/ExaDev/github-runner/commit/88f9f05057258dfe916545c3ad9ce4c9a34f95af))
* drop the egress and network-state probes from the mesh test ([8f17f0d](https://github.com/ExaDev/github-runner/commit/8f17f0daee849ae0782f095a055a0cfdad71dfb3))
* exercise Litestream replication and Headscale standby promotion ([0e2449b](https://github.com/ExaDev/github-runner/commit/0e2449b1fdbf433d8b0ff0bced66b444ecbcb240))
* give the Litestream test a port of its own ([d10dd48](https://github.com/ExaDev/github-runner/commit/d10dd4818609c2661235c068a8abde446395c202))
* probe which runner picks up runs-on: ubuntu-latest ([2a6d8c9](https://github.com/ExaDev/github-runner/commit/2a6d8c915bcda85de067b5314dad9da2fc0fc46b))
* record the runner's egress throughout the mesh test ([878c444](https://github.com/ExaDev/github-runner/commit/878c444ba06da58337b9bc2caca3e78980d8ed74))
* run the mesh test against the role-managed cluster directory ([df42184](https://github.com/ExaDev/github-runner/commit/df421846696822205b5cf59856e0b0cada72c692))
* snapshot the Docker host's network before the cold restart and on failure ([a24809b](https://github.com/ExaDev/github-runner/commit/a24809bd93480340e49dcf6ecd3d1c1a46747ca8))
* wait for the mesh to converge before failing a pod reachability check ([41b9205](https://github.com/ExaDev/github-runner/commit/41b9205485ef69c756140a55a898a2a0512605be))

### Build System

* add semantic-release and commitlint devDependencies ([09d5539](https://github.com/ExaDev/github-runner/commit/09d55392c22e236d6fedf417681969aa1380e0e5))
* **release:** bump docker/metadata-action to its current major ([9770bc9](https://github.com/ExaDev/github-runner/commit/9770bc9626ed298a6a44873618d980d410fed66b))

### Continuous Integration

* always install the pinned Docker Compose for the mesh and Litestream tests ([ee9ddcd](https://github.com/ExaDev/github-runner/commit/ee9ddcdde604428aa6a4ba16181363fd565e5d9b))
* drop the input that ran the mesh test on ubuntu-latest ([7c56ba2](https://github.com/ExaDev/github-runner/commit/7c56ba284ef7ba325f93861e8446de73034e9635))
* let a manual mesh integration run choose ubuntu-latest ([282de72](https://github.com/ExaDev/github-runner/commit/282de72fc4bb7366084987f50e6cdfaa0f0279d4))
* lint the collection with ansible-lint's production profile ([1698dd2](https://github.com/ExaDev/github-runner/commit/1698dd2e6fb070d2eaf94535d41138f0eacb63b2))
* push release commits with a deploy key instead of a GitHub App token ([4dcd7b2](https://github.com/ExaDev/github-runner/commit/4dcd7b28b306a3832b377b2509914527c7535e3a))
* run CI, mesh and Litestream tests on GitHub-hosted runners ([47f9077](https://github.com/ExaDev/github-runner/commit/47f9077d7d4e0099448fb1211672e66f762777ae))
* run commitlint from the repo and put ansible-lint on PATH ([e49cc21](https://github.com/ExaDev/github-runner/commit/e49cc21e132aa96a5d6ddc7968737dfa302122cc))
* run the release and image builds on GitHub-hosted runners ([cccdfc6](https://github.com/ExaDev/github-runner/commit/cccdfc666a481474a46c97d34ab901357d17c482))
* syntax-check every top-level playbook ([dc26796](https://github.com/ExaDev/github-runner/commit/dc26796ffbdc2d4bcb41fdc613fada488ab7993c)), closes [#30](https://github.com/ExaDev/github-runner/issues/30)

### Miscellaneous Chores

* add a yamllint config for this project's own conventions ([d635bf1](https://github.com/ExaDev/github-runner/commit/d635bf18820a392fa342793d06447897dcd2140f))
* declare the collection's Ansible requirement and the secrets role's cross-role facts ([633fd4c](https://github.com/ExaDev/github-runner/commit/633fd4ccbf84cf19963fb50d456a702be8295d29))
* exclude release tooling from the built collection and git ([ce9e4b5](https://github.com/ExaDev/github-runner/commit/ce9e4b5eb5f3a965552daa82aa3a9ba8274a6ef5))
* license the project under MIT ([29913c3](https://github.com/ExaDev/github-runner/commit/29913c33de70f5c23d9e7973575f5b60c8636af7))
* unignore CLAUDE.md and AGENTS.md ([981f79b](https://github.com/ExaDev/github-runner/commit/981f79bb968426a52cde472811aca9524a7b2b46))

# Changelog

Release entries are generated automatically at release time and prepended above this line.
