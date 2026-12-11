"""Names the Go standard library defines as exported methods. Generated; do not edit.

Source: go version go1.27.3 darwin/arm64, every exported type in `std`, methods of T and *T.
Regenerate with `python tools/generate_go_std_names.py`.
"""

from __future__ import annotations

GO_STD_MEMBER_NAMES = frozenset(
    """
    AOffset Abs Acc Accept AcceptTCP AcceptUnix Add AddAttrs AddCert AddCertWithConstraint AddCookie
    AddDate AddExistingFiles AddFS AddFile AddFloat AddInsecureBypassPattern AddLine
    AddLineColumnInfo AddLineInfo AddMethod AddParseTree AddSection AddTrustedOrigin AddTypes Addr
    AddrPort AddressList AddressSize Addressable Addrs After Alert Align Alignof AllocedBytesPerOp
    AllocsPerOp Alpha16At AlphaAt And AndNot Anonymous Any Append AppendBinary AppendCertsFromPEM
    AppendDecode AppendEncode AppendFormat AppendText AppendTo AppendToken AppendUint16 AppendUint32
    AppendUint64 Arg Args ArtifactDir As16 As4 AsSlice Assignable AssignableTo At Attr AttrField
    Attrs Auth Available AvailableBuffer Back Base BaseName Basic BasicAuth Before Begin BeginTx
    Binomial Bit BitLen Bits BlankBefore BlankBetween BlockSize Bool BoolFunc BoolVar Boundary
    Bounds Broadcast Buffer Buffered BuildNameToCertificate ByteOrder Bytes CMYKAt
    COFFSymbolReadSectionDefAux COffset Call CallSlice CanAddr CanComplex CanConvert CanFloat CanInt
    CanInterface CanSeq CanSeq2 CanSet CanUint CancelRequest Canon Canonicalize Cap CapNames
    Certificate ChanDir Chdir Check CheckCRLSignature CheckNamedValue CheckSignature
    CheckSignatureFrom Child Children Chmod Chown Chtimes Cleanup Clear Client Clock Clone Close
    CloseClientConnections CloseIdleConnections CloseNotify CloseRead CloseWithError CloseWrite Cmd
    Cmp CmpAbs ColorIndexAt ColorModel ColumnConverter ColumnTypeDatabaseTypeName ColumnTypeLength
    ColumnTypeNullable ColumnTypePrecisionScale ColumnTypeScanType ColumnTypes Columns
    CombinedOutput Comment Comments Commit Common Compact Comparable Compare CompareAndDelete
    CompareAndSwap Complete Complex Conn Connect ConnectionState Constraint Contains Context
    Continued Control Convert ConvertValue ConvertibleTo Cookie Cookies CookiesNamed Copy CopyList
    CopyPipe CoreDump Count Create CreateCRL CreateFormField CreateFormFile CreateHeader CreatePart
    CreateRaw Crit CryptBlocks Curve DWARF Data DataOffset DatabaseTypeName Date Day Deadline Debug
    DebugContext Decapsulate DecimalSize Decode DecodeElement DecodeHeader DecodeString DecodeValue
    DecodedLen Decrypt DecryptTicket DefaultID DefaultMask DefaultURL DefinedTemplates Defn Del
    Delete Delims Denom DeriveKeyPair Dial DialContext DialIP DialTCP DialUDP DialUnix Dir
    DisallowUnknownFields Discard Div DivMod Divide Do Done DotReader DotWriter Double Draw Driver
    Duration DurationVar Dx Dy DynString DynValue DynamicSymbols DynamicVersionNeeds DynamicVersions
    ECDH Elapsed Elem Embedded EmbeddedType EmbeddedTypes Emerg Empty EnableFullDuplex Enabled
    Encapsulate EncapsulationKey Encapsulator Encode EncodeElement EncodeToString EncodeToken
    EncodeValue EncodedLen Encrypt EncryptTicket End EndRequest EndResponse Entry Environ Eq Equal
    EqualASN1OID Err Error ErrorContext ErrorHandling Errorf EscapedFragment EscapedPath Eval
    ExactString Exec ExecContext Execute ExecuteTemplate ExitCode ExitStatus Exited Exp ExpFloat64
    Expand ExpandString ExplicitMethod ExplicitMethods Export ExportKeyingMaterial Exported
    Extension FS Fail FailNow Failed Fatal Fatalf Fatalln Fd Field FieldAlign FieldByIndex
    FieldByIndexErr FieldByName FieldByNameFunc FieldPos Fields File FileInfo FileLine FileName
    Files FillBytes FillFromRDNSequence Filter Find FindAll FindAllIndex FindAllString
    FindAllStringIndex FindAllStringSubmatch FindAllStringSubmatchIndex FindAllSubmatch
    FindAllSubmatchIndex FindIndex FindReaderIndex FindReaderSubmatchIndex FindString
    FindStringIndex FindStringSubmatch FindStringSubmatchIndex FindSubmatch FindSubmatchIndex Flag
    Flags Float Float32 Float64 Float64Histogram Float64Var FloatPrec FloatString Flush
    FormDataContentType FormFile FormName FormValue Format Fprint Front FullName Func Funcs Fuzz GCD
    Generate GenerateKey Get Glob Gname Go GoString GoVersion GobDecode GobEncode Gray16At GrayAt
    Group GroupIds Grow HTML HTTP1 HTTP2 Handle HandleData HandleFunc HandleHTTP Handler Handshake
    HandshakeContext Has HasExpired HasNextResultSet HasOk Hash HashFunc Head Header Hello Helper
    Hijack Hostname Hour Hours ID ISOWeek Id Implements Import ImportDir ImportFrom Imported
    ImportedLibraries ImportedSymbols Imports In InFlight InUseBytes InUseObjects Indent Index
    Indirect Info InfoContext Init Innermost InputOffset InputPos Ins Insert InsertAfter
    InsertBefore Inset Int Int31 Int31n Int32 Int32N Int63 Int63n Int64 Int64N Int64Var IntN IntVar
    Interface InterfaceData Intersect Intn Inv Is Is4 Is4In6 Is6 IsAbs IsAlias IsBuiltin IsCommand
    IsComparable IsDST IsDir IsExported IsField IsGlobalUnicast IsHidden IsImplicit IsInf IsInt
    IsInt64 IsInterfaceLocalMulticast IsKeyword IsLinkLocalMulticast IsLinkLocalUnicast IsLiteral
    IsLoopback IsMethodSet IsMulticast IsNil IsOnCurve IsOperator IsPrivate IsRegular IsSingleIP
    IsType IsUint64 IsUnspecified IsValid IsValue IsVariadic IsVoid IsZero Iterate JSONOptions
    JoinPath KEM Key Kill Kind LastInsertId LastToken Lchown Len Length Less Level Line LineCount
    LineReader LineStart LineToPC Lines Link Listen ListenAndServe ListenAndServeTLS ListenPacket
    LiteralPrefix Load LoadAndDelete LoadOrStore Local LocalAddr Location Lock Log LogAttrs LogValue
    LogValuer Logf Longest Lookup LookupAddr LookupCNAME LookupFunc LookupHost LookupIP LookupIPAddr
    LookupMX LookupNS LookupNetIP LookupParent LookupPort LookupSRV LookupSym LookupTXT Loop Lsh
    Lstat Mail MantExp MapIndex MapKeys MapRange MarkComplete MarkImplicit Markdown MarshalBinary
    MarshalJSON MarshalJSONTo MarshalText MarshalXML MarshalXMLAttr Mask Masked Match
    MatchEmptyWidth MatchFile MatchReader MatchRune MatchRunePos MatchString MaxCap MemString
    MergeLine Method MethodByName Methods Microseconds Milliseconds MinPrec Minute Minutes Mkdir
    MkdirAll Mod ModInverse ModSqrt ModTime Mode Month More Move MoveAfter MoveBefore MoveToBack
    MoveToFront Mul MulRange MulticastAddrs MultipartReader MultipathTCP Multistream N NArg NFlag
    NRGBA64At NRGBAAt NYCbCrAAt Name Names Nano Nanosecond Nanoseconds Neg NetConn Network New
    NewClientConn NewPrivateKey NewPublicKey Next NextEvent NextPart NextRawPart NextResultSet
    NextRow NonceSize Noop NormFloat64 Not Notice NsPerOp Nullable Num NumAttrs NumChildren
    NumEmbeddeds NumExplicitMethods NumField NumFields NumIn NumInput NumMethod NumMethods NumOut
    NumSubexp OCSPResponse OID Obj ObjectOf Offset Offsetsof Opaque Open OpenConnector OpenFile
    OpenRaw OpenRoot Option Options Or Origin Out Outer Output OutputOffset Outs OverflowComplex
    OverflowFloat OverflowInt OverflowUint Overhead Overlaps PCToFunc PCToLine PackageName Panic
    Panicf Panicln Parallel Parameters Params Parent Parse ParseArgs ParseFS ParseFiles ParseForm
    ParseGlob ParseList ParseMultipartForm Parsed Parser Password Path PathValue Peek PeekKind
    Pending Perm Pid Pin Ping PingContext PixOffset Pkg PkgNameOf PkgPath Pointer Pop Port Pos
    Position PositionFor Post PostForm PostFormValue Prec Precedence Precision Precompute Prefix
    Prepare PrepareContext Prev Print PrintDefaults Printer Printf PrintfLine Println ProbablyPrime
    ProtoAtLeast Public PublicKey PublicKeySize PublicSuffix Push PushBack PushBackList PushFront
    PushFrontList Put PutUint16 PutUint32 PutUint64 Quantize Query QueryContext QueryRow
    QueryRowContext Quit Quo QuoRem RGBA RGBA64At RGBAAt RLock RLocker RUnlock Rand Range Ranges Rat
    RatString Raw RawToken Rcpt Read ReadAll ReadAt ReadByte ReadBytes ReadCodeLine
    ReadContinuedLine ReadContinuedLineBytes ReadDir ReadDotBytes ReadDotLines ReadFile ReadForm
    ReadFrom ReadFromIP ReadFromUDP ReadFromUDPAddrPort ReadFromUnix ReadLine ReadLineBytes ReadLink
    ReadMIMEHeader ReadMsgIP ReadMsgUDP ReadMsgUDPAddrPort ReadMsgUnix ReadRequestBody
    ReadRequestHeader ReadResponse ReadResponseBody ReadResponseHeader ReadRune ReadSlice ReadString
    ReadToken ReadValue Readdir Readdirnames Reader Readlink ReceiverName Recv RecvTypeParams
    Redacted Referer Register RegisterCompressor RegisterDecompressor RegisterName
    RegisterOnShutdown RegisterProtocol Release Rem RemoteAddr Remove RemoveAll RemoveFile
    RemoveMultiples Rename Replace ReplaceAll ReplaceAllFunc ReplaceAllLiteral
    ReplaceAllLiteralString ReplaceAllString ReplaceAllStringFunc ReportAllocs ReportMetric
    RequestURI Reserve Reset ResetSession ResetTimer Resolve ResolveReference Result Results
    ResumptionState Rhs RightAlign Rollback Round RoundTrip RowsAffected Rsh Run RunParallel
    RuntimeError ScalarBaseMult ScalarMult Scan ScanColumn ScanType Scope Seal Search Second Seconds
    Section SectionByType Seed Seek SeekPC Segment Send SendSessionTicket Seq Seq2 Serve ServeCodec
    ServeConn ServeHTTP ServeRequest ServeTLS Set SetAlpha SetAlpha16 SetBasicAuth SetBit SetBits
    SetBool SetBoundary SetBytes SetCMYK SetCap SetColorIndex SetComment SetComplex
    SetConnMaxIdleTime SetConnMaxLifetime SetConstraint SetControllen SetCookies SetDeadline
    SetDenyHandler SetEscapeHTML SetFlags SetFloat SetFloat64 SetFrac SetFrac64 SetGray SetGray16
    SetHTTP1 SetHTTP2 SetImports SetIndent SetInf SetInt SetInt64 SetIterKey SetIterValue
    SetKeepAlive SetKeepAliveConfig SetKeepAlivePeriod SetKeepAlivesEnabled SetKind SetLen SetLines
    SetLinesForContent SetLinger SetMantExp SetMapIndex SetMaxIdleConns SetMaxOpenConns SetModTime
    SetMode SetMultipathTCP SetNRGBA SetNRGBA64 SetName SetNoDelay SetOffset SetOutput
    SetParallelism SetPathValue SetPointer SetPos SetPrec SetPrefix SetRGBA SetRGBA64 SetRat
    SetReadBuffer SetReadDeadline SetSeed SetSessionTicketKeys SetStateHook SetString
    SetTransportParameters SetTree SetTypeParams SetURL SetUint SetUint64 SetUnderlying
    SetUnencryptedHTTP2 SetUnlinkOnClose SetWriteBuffer SetWriteDeadline SetXForwarded SetZero
    Setenv Shuffle Shutdown Sign SignDeterministic SignMessage Signal Signaled Signature
    SignatureSize Signbit Simplify Size Sizeof Skip SkipChildren SkipNow SkipSpace SkipValue Skipf
    Skipped Slice Slice3 Sort Source Split Sqrt SrcDirs Stack StackDepth StackIndex StackPointer
    Start StartCond StartRequest StartResponse StartTLS StartTimer Stat Static Stats StderrPipe
    StdinPipe StdoutPipe Stmt StmtContext Stop StopSignal StopTimer Stopped Store StoreSession
    Strict String StringExpanded StringVar Sub SubImage SubexpIndex SubexpNames Subjects Success Sum
    Sum32 Sum64 SupportsCertificate Swap SymByAddr Symbols Symlink Sync Synopsis Sys SysUsage
    SyscallConn SystemTime TLSConnectionState Tag Tell TempDir Templates Temporary Term Terms Text
    TextVar Tilde Time Timeout To16 To4 ToLower ToRDNSequence ToTitle ToUpper Token TokenText Tokens
    TrailingZeroBits TrapCause Truncate TryLock TryRLock TryRecv TrySend Type TypeArgs TypeOf
    TypeParams Types UTC Uint Uint16 Uint32 Uint32N Uint64 Uint64N Uint64Var UintN UintVar Uname
    Underlying UnencryptedHTTP2 Union Unix UnixMicro UnixMilli UnixNano Unlink Unlock Unmap
    UnmarshalBinary UnmarshalJSON UnmarshalJSONFrom UnmarshalText UnmarshalXML UnmarshalXMLAttr
    Unpin UnreadBuffer UnreadByte UnreadRune UnsafeAddr UnsafePointer Unwrap Update UseNumber
    UserAgent UserTime Username Val Valid Validate Value Values Var Variables Variadic Verify
    VerifyHostname Visit VisitAll Wait Warn WarnContext Warning Weekday Width With WithAttrs
    WithContext WithGroup WithHandle WithPadding WithZone Write WriteAll WriteAt WriteByte
    WriteField WriteFile WriteHeader WriteMsgIP WriteMsgUDP WriteMsgUDPAddrPort WriteMsgUnix
    WriteProxy WriteRequest WriteResponse WriteRune WriteString WriteSubset WriteTo WriteToIP
    WriteToUDP WriteToUDPAddrPort WriteToUnix WriteToken WriteValue Writer XORKeyStream Xor YCbCrAt
    YOffset Year YearDay Zone ZoneBounds
    """.split()
)
