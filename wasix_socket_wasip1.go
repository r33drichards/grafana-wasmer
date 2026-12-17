//go:build wasip1

package net

import (
 "context"
 "os"
 "syscall"
 "time"
 "unsafe"
)

// These layouts and enum values match Wasmer 7.6.0's WASIX socket ABI.
type wasixAddress struct { Family uint8; Padding uint8; Bytes [18]byte }
type wasixIP struct { Family uint8; Padding uint8; Bytes [16]byte }
// lib/wasi-types/src/wasi/bindings.rs: Sockoption::ReuseAddr (not ReusePort).
const wasixReuseAddr uint32 = 2

func boolint(value bool) int { if value { return 1 }; return 0 }

//go:wasmimport wasix_32v1 sock_open
//go:noescape
func wasixOpen(family, kind, protocol uint32, fd *uint32) syscall.Errno
//go:wasmimport wasix_32v1 sock_bind
//go:noescape
func wasixBind(fd uint32, addr unsafe.Pointer) syscall.Errno
//go:wasmimport wasix_32v1 sock_connect
//go:noescape
func wasixConnect(fd uint32, addr unsafe.Pointer) syscall.Errno
//go:wasmimport wasix_32v1 sock_listen
//go:noescape
func wasixListen(fd, backlog uint32) syscall.Errno
//go:wasmimport wasix_32v1 sock_addr_local
//go:noescape
func wasixLocal(fd uint32, addr unsafe.Pointer) syscall.Errno
//go:wasmimport wasix_32v1 sock_addr_peer
//go:noescape
func wasixPeer(fd uint32, addr unsafe.Pointer) syscall.Errno
//go:wasmimport wasix_32v1 sock_status
//go:noescape
func wasixStatus(fd uint32, status *uint8) syscall.Errno
//go:wasmimport wasix_32v1 sock_get_opt_size
//go:noescape
func wasixOptionSize(fd, option uint32, value *uint64) syscall.Errno
//go:wasmimport wasix_32v1 sock_set_opt_flag
//go:noescape
func wasixOptionFlag(fd, option, value uint32) syscall.Errno
//go:wasmimport wasix_32v1 resolve
//go:noescape
func wasixResolve(host unsafe.Pointer, length, port uint32, addresses unsafe.Pointer, capacity uint32, count *uint32) syscall.Errno

func wasixEncode(addr sockaddr, family int) (wasixAddress, error) {
 a,ok:=addr.(*TCPAddr);if !ok||a==nil {return wasixAddress{},syscall.EAFNOSUPPORT}
 if a.Port<0||a.Port>65535 {return wasixAddress{},syscall.EINVAL}
 var out wasixAddress
 // The host ABI reads input ports as little endian and writes output ports as big endian.
 out.Bytes[0]=byte(a.Port);out.Bytes[1]=byte(a.Port>>8)
 if family==syscall.AF_INET {
  out.Family=1;ip:=a.IP.To4()
  if len(a.IP)!=0&&ip==nil{return out,syscall.EAFNOSUPPORT}
  copy(out.Bytes[2:6],ip)
 } else if family==syscall.AF_INET6 {
  out.Family=2;ip:=a.IP.To16()
  if a.Zone!=""||len(a.IP)!=0&&ip==nil{return out,syscall.EAFNOSUPPORT}
  copy(out.Bytes[2:18],ip)
 } else {return out,syscall.EAFNOSUPPORT}
 return out,nil
}

func wasixDecode(addr wasixAddress) *TCPAddr {
 a:=&TCPAddr{Port:int(addr.Bytes[0])<<8|int(addr.Bytes[1])}
 if addr.Family==1 {a.IP=append(IP(nil),addr.Bytes[2:6]...)} else if addr.Family==2 {a.IP=append(IP(nil),addr.Bytes[2:18]...)}
 return a
}

func wasixAddresses(fd *netFD) {
 var a wasixAddress
 if wasixLocal(uint32(fd.pfd.Sysfd),unsafe.Pointer(&a))==0 {fd.laddr=wasixDecode(a)}
 if wasixPeer(uint32(fd.pfd.Sysfd),unsafe.Pointer(&a))==0 {fd.raddr=wasixDecode(a)}
}

func socket(ctx context.Context, network string, family, sotype, proto int, ipv6only bool, laddr, raddr sockaddr, control func(context.Context,string,string,syscall.RawConn)error) (result *netFD, resultErr error) {
 if a,ok:=laddr.(*TCPAddr);ok&&a==nil {laddr=nil}
 if a,ok:=raddr.(*TCPAddr);ok&&a==nil {raddr=nil}
 if err:=ctx.Err();err!=nil{return nil,mapErr(err)}
 if sotype!=syscall.SOCK_STREAM||family!=syscall.AF_INET&&family!=syscall.AF_INET6 {return nil,os.NewSyscallError("socket",syscall.EAFNOSUPPORT)}
 af:=uint32(1);if family==syscall.AF_INET6 {af=2}
 var raw uint32
 if e:=wasixOpen(af,1,6,&raw);e!=0{return nil,os.NewSyscallError("sock_open",e)}
 fd:=newFD(network,int(raw));fd.family=family;fd.sotype=sotype
 defer func(){if resultErr!=nil {fd.Close()}}()
 if err:=syscall.SetNonblock(int(raw),true);err!=nil{return nil,err}
 if err:=fd.init();err!=nil{return nil,err}
 if ipv6only {if e:=wasixOptionFlag(raw,5,1);e!=0{return nil,os.NewSyscallError("IPV6_V6ONLY",e)}}
 // Match Go's native setDefaultListenerSockopts: permit immediate restart
 // after accepted connections enter TIME_WAIT. Keep live listeners exclusive.
 // Wasmer consumes this property in sock_bind, so set it before binding.
 if raddr==nil {if e:=wasixOptionFlag(raw,wasixReuseAddr,1);e!=0{return nil,os.NewSyscallError("SO_REUSEADDR",e)}}
 if control!=nil {
  addr:="";if raddr!=nil {addr=raddr.String()} else if laddr!=nil {addr=laddr.String()}
  if err:=control(ctx,network,addr,newRawConn(fd));err!=nil{return nil,err}
 }
 if laddr!=nil {
  a,err:=wasixEncode(laddr,family);if err!=nil{return nil,err}
  if e:=wasixBind(raw,unsafe.Pointer(&a));e!=0{return nil,os.NewSyscallError("sock_bind",e)}
 }
 if raddr==nil {
  if e:=wasixListen(raw,128);e!=0{return nil,os.NewSyscallError("sock_listen",e)}
 } else {
  a,err:=wasixEncode(raddr,family);if err!=nil{return nil,err}
  if deadline,ok:=ctx.Deadline();ok {if err:=fd.pfd.SetWriteDeadline(deadline);err!=nil{return nil,err}}
  stop:=context.AfterFunc(ctx,func(){_ = fd.pfd.SetWriteDeadline(time.Unix(1,0))})
  defer func(){stop();if ctx.Err()!=nil&&resultErr==nil {result=nil;resultErr=mapErr(ctx.Err())};_ = fd.pfd.SetWriteDeadline(time.Time{})}()
  e:=wasixConnect(raw,unsafe.Pointer(&a))
  if e!=0&&e!=syscall.EINPROGRESS&&e!=syscall.EAGAIN&&e!=syscall.EALREADY {return nil,os.NewSyscallError("sock_connect",e)}
  for e!=0 {
   if err:=fd.pfd.WaitWrite();err!=nil {if ctx.Err()!=nil{return nil,mapErr(ctx.Err())};return nil,err}
   var last uint64
   if status:=wasixOptionSize(raw,11,&last);status!=0{return nil,os.NewSyscallError("SO_ERROR",status)}
   if last!=0{return nil,os.NewSyscallError("sock_connect",syscall.Errno(last))}
   var status uint8
   if errno:=wasixStatus(raw,&status);errno!=0{return nil,errno}
   if status==1 {break}
   if status==2||status==3{return nil,syscall.ECONNREFUSED}
  }
  fd.isConnected=true
 }
 wasixAddresses(fd)
 fd.setAddr(fd.laddr,fd.raddr)
 return fd,nil
}

func wasixLookupIP(ctx context.Context, network, host string) ([]IPAddr,error) {
 if err:=ctx.Err();err!=nil{return nil,mapErr(err)}
 if host==""{return nil,&DNSError{Name:host,Err:"empty host"}}
 // Retain explicit hosts-file mappings before asking the host resolver.
 if values,_:=lookupStaticHost(host);len(values)>0 {
  out:=make([]IPAddr,0,len(values));for _,v:=range values {ip:=ParseIP(v);if ip!=nil&&(network!="ip4"||ip.To4()!=nil)&&(network!="ip6"||ip.To4()==nil){out=append(out,IPAddr{IP:ip})}}
  if len(out)>0{return out,nil}
 }
 var addresses [64]wasixIP;var count uint32
 e:=wasixResolve(unsafe.Pointer(unsafe.StringData(host)),uint32(len(host)),0,unsafe.Pointer(&addresses[0]),uint32(len(addresses)),&count)
 if err:=ctx.Err();err!=nil{return nil,mapErr(err)}
 if e!=0{return nil,&DNSError{Name:host,Err:e.Error(),IsTemporary:e==syscall.EAGAIN}}
 if count>uint32(len(addresses)){return nil,&DNSError{Name:host,Err:"invalid resolver response"}}
 out:=make([]IPAddr,0,count)
 for _,addr:=range addresses[:count] {
  var ip IP
  if addr.Family==1&&network!="ip6" {ip=append(IP(nil),addr.Bytes[:4]...)} else if addr.Family==2&&network!="ip4" {ip=append(IP(nil),addr.Bytes[:]...)}
  if ip!=nil {out=append(out,IPAddr{IP:ip})}
 }
 if len(out)==0{return nil,&DNSError{Name:host,Err:"no suitable address",IsNotFound:true}}
 return out,nil
}
